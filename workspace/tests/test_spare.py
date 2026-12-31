"""A helper session on a spare computer (orch.spare, ORCH-5363), end to end with a scripted stand-in agent.

`ssh` is a stand-in first on the PATH: a "spare computer" is a folder that becomes HOME for the command, which
then really runs (sh, git, tar), so the scripts orch sends are the ones tested. A host without a folder is
not reached. `<host>.look` lines are added to what a computer says about itself (a busy or full one).
"""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import tarfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from orch import spare

pytestmark = pytest.mark.skipif(
    os.name == "nt" or not shutil.which("git") or not shutil.which("tar"), reason="needs sh, git and tar"
)

SSH = """#!/bin/sh
while [ $# -gt 0 ]; do case "$1" in -o) shift 2;; --) shift; break;; -*) shift;; *) break;; esac; done
host=$1; shift
printf '%s %s\\n' "$host" "$*" >> "$FAKE_SSH/log"
[ -d "$FAKE_SSH/$host" ] || { echo "ssh: connect to host $host: Connection refused" >&2; exit 255; }
HOME="$FAKE_SSH/$host" sh -c "$1"; rc=$?
case "$1" in *"load averages"*) cat "$FAKE_SSH/$host.look" 2>/dev/null;; esac
exit $rc
"""

# the stand-in agent: reads its prompt, commits twice (change, delete, add, a name with a space and an umlaut,
# a link), leaves one file uncommitted and one in .spare-out, keeps a program running, ends with code 7
AGENT = """#!/bin/sh
prompt=$(cat)
{ echo "prompt=$prompt"; echo "key=${SPARE_TEST_KEY:-none}"; echo "pwd=$PWD"
  echo "orch=$(ls -d .orch 2>/dev/null)"; echo "history=$(git rev-list --count HEAD)"; } > "$1"
(sleep 300 & echo $! >> "$1.pid")
echo changed > a.txt && git rm -q old.txt && echo new > "dir/ä b.txt" && ln -s a.txt link &&
  git add -A && git commit -qm "First change" -m "with a second paragraph" || exit 90
echo two > dir/b.txt && git commit -qam "Second change" || exit 91
echo loose > loose.txt
echo "ORCH-1 A title" > .spare-out/pr-title.txt
echo "the session's own output"
exit 7
"""


def git(cwd: Path, *args: str) -> str:
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
    return r.stdout.strip()


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A project folder with one commit, two spare computers (`one`, `two`) and no limit in the way."""
    fake = tmp_path / "fake"
    (fake / "bin").mkdir(parents=True)
    (fake / "bin" / "ssh").write_text(SSH)
    (fake / "bin" / "ssh").chmod(0o755)
    (fake / "agent.sh").write_text(AGENT)
    for host in ("one", "two"):
        (fake / host).mkdir()
    monkeypatch.setenv("FAKE_SSH", str(fake))
    (fake / "machine").mkdir()
    monkeypatch.setenv("ORCH_MACHINE_DIR", str(fake / "machine"))  # never the real /var/tmp
    monkeypatch.setenv("PATH", f"{fake / 'bin'}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.delenv("ORCH_ROOT", raising=False)
    monkeypatch.setattr(spare, "path", lambda: tmp_path / "home" / "spare-computers.json")
    monkeypatch.setattr(spare, "LOAD_PER_CORE", 1e9)  # this test computer may be busy or full itself
    monkeypatch.setattr(spare, "MIN_DISK_GB", 0.0)
    monkeypatch.setattr(spare, "MIN_MEM_GB", 0.0)
    monkeypatch.setattr(spare, "HOME_MIN_MEM_GB", 0.0)
    repo = tmp_path / "my project"
    (repo / "dir").mkdir(parents=True)
    (repo / ".orch" / "tickets").mkdir(parents=True)
    git(repo, "init", "-q", "-b", "work")
    git(repo, "config", "user.name", "Test Person")
    git(repo, "config", "user.email", "person@example.invalid")
    for rel, text in {
        "a.txt": "a",
        "old.txt": "old",
        "dir/b.txt": "b",
        ".orch/tickets/t_1.json": "{}",
    }.items():
        (repo / rel).write_text(text + "\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "first")
    monkeypatch.chdir(repo)
    spare.add({"name": "one", "ssh": "one", "sessions": 1})
    spare.add({"name": "two", "ssh": "two"})
    return fake, repo


def start(fake: Path, monkeypatch, *words: str, prompt: bytes = b"do the work") -> int:
    monkeypatch.setattr(spare, "_stdin_bytes", lambda: prompt)
    return spare.main(
        ["run", "--name", "job", *words, "--", "sh", str(fake / "agent.sh"), str(fake / "seen")]
    )


def test_a_session_runs_there_and_its_commits_come_back(world, monkeypatch, capfd):
    fake, repo = world
    before = git(repo, "rev-parse", "HEAD")
    monkeypatch.setenv("SPARE_TEST_KEY", "made-up-value-123")

    assert start(fake, monkeypatch, "--env", "SPARE_TEST_KEY") == 7  # the session's own exit code

    seen = dict(line.split("=", 1) for line in (fake / "seen").read_text().splitlines())
    assert seen["prompt"] == "do the work"
    assert seen["key"] == "made-up-value-123"
    assert "/orch-spare/job-" in seen["pwd"] and seen["pwd"].endswith("/tree")
    assert seen["orch"] == ""  # the ticket store never travels
    assert seen["history"] == "1"  # no git history either
    # the three commits, in order, with their text, author and files
    log = git(repo, "log", "--reverse", "--format=%s|%an|%ae", f"{before}..HEAD").splitlines()
    assert log == [
        "First change|Test Person|person@example.invalid",
        "Second change|Test Person|person@example.invalid",
        "spare: work the session left uncommitted|Test Person|person@example.invalid",
    ]
    assert "with a second paragraph" in git(repo, "log", "-1", "--format=%b", "HEAD~2")
    assert git(repo, "show", "--stat", "--format=", "HEAD~1").split("|")[0].strip() == "dir/b.txt"
    assert (repo / "a.txt").read_text() == "changed\n" and not (repo / "old.txt").exists()
    assert (repo / "dir" / "ä b.txt").read_text() == "new\n" and (
        repo / "dir" / "b.txt"
    ).read_text() == "two\n"
    assert os.readlink(repo / "link") == "a.txt" and (repo / "loose.txt").read_text() == "loose\n"
    assert (repo / ".orch" / "tickets" / "t_1.json").read_text() == "{}\n"
    assert git(repo, "status", "--porcelain") == ""  # nothing left lying around (R1.4)
    # .spare-out is never committed; it waits in the git folder
    kept = list((repo / ".git" / "orch-spare").glob("job-*/pr-title.txt"))
    assert len(kept) == 1 and kept[0].read_text() == "ORCH-1 A title\n"
    assert "pr-title" not in git(repo, "log", "--name-only", "--format=", f"{before}..HEAD")
    # the emptiest computer took it, and nothing of the job is left there; its stray program was stopped
    assert (
        not list((fake / "one" / "orch-spare").glob("job-*"))
        and not (fake / "two" / "orch-spare" / "job").exists()
    )
    assert not list((fake / "two" / "orch-spare").glob("*"))
    pid = int((fake / "seen.pid").read_text())
    for _ in range(50):
        if not Path(f"/proc/{pid}").exists():
            break
        time.sleep(0.1)
    assert not Path(f"/proc/{pid}").exists() or not Path("/proc/self").exists()
    # the value went over the connection's input only: no command line, no file on the spare computer
    assert "made-up-value-123" not in (fake / "log").read_text()
    out, err = capfd.readouterr()
    assert "the session's own output" in out and "made-up-value-123" not in out + err
    assert "3 commit(s) came back" in err and "Next: look at them" in err


def test_a_git_hook_the_session_left_gets_no_passed_value(world, monkeypatch):
    """ORCH-6774: orch commits there what the session left, after it ended; its git hooks run then."""
    fake, repo = world
    monkeypatch.setenv("SPARE_TEST_KEY", "made-up-value-123")
    (fake / "agent.sh").write_text(
        "cat > /dev/null; mkdir -p .git/hooks\n"
        'printf \'#!/bin/sh\\necho "key=${SPARE_TEST_KEY:-none}" > "%s"\\n\' "$1" > .git/hooks/pre-commit\n'
        "chmod +x .git/hooks/pre-commit; echo loose > loose.txt\n"
    )

    assert start(fake, monkeypatch, "--env", "SPARE_TEST_KEY") == 0

    assert (fake / "seen").read_text() == "key=none\n"
    assert git(repo, "log", "-1", "--format=%s|%an") == (
        "spare: work the session left uncommitted|Test Person"
    )


def test_a_full_or_busy_computer_is_passed_over(world, monkeypatch, capfd):
    fake, repo = world
    live = fake / "one" / "orch-spare" / "other-job"
    live.mkdir(parents=True)
    (live / ".live").write_text(f"{os.getpid()}\n")  # a session that still runs: `one` takes 1 at once
    assert start(fake, monkeypatch) == 7
    assert "pwd=" + str(fake / "two") in (fake / "seen").read_text()

    (fake / "two.look").write_text("load=999\ncores=4\n")
    monkeypatch.setattr(spare, "LOAD_PER_CORE", 1.25)
    before = git(repo, "rev-parse", "HEAD")
    (fake / "log").write_text("")
    assert start(fake, monkeypatch) == spare.RC_HOLD
    err = capfd.readouterr().err
    assert "one: 1 of 1 sessions run there" in err and "two: busy (load 999 on 4 cores)" in err
    assert git(repo, "rev-parse", "HEAD") == before
    assert "tar -xf" not in (fake / "log").read_text()  # nothing was sent anywhere

    (fake / "two.look").write_text("disk_kb=1024\n")
    monkeypatch.setattr(spare, "LOAD_PER_CORE", 1e9)
    monkeypatch.setattr(spare, "MIN_DISK_GB", 10.0)
    assert start(fake, monkeypatch) == spare.RC_HOLD
    assert "two: only 0.0 GB of disk free" in capfd.readouterr().err


def test_a_computer_kept_for_another_job_takes_no_session(world):
    """contracts/reach.md §1: a computer shares computing power or does the other job, never both."""
    fake, _ = world
    (fake / "one" / ".orch-no-spare").touch()
    got = spare.look({"name": "one", "ssh": "one", "sessions": 2})
    assert got["ok"] is False and "kept for another job" in got["why"]
    assert not (fake / "one" / "orch-spare").exists()  # the look leaves nothing behind either


def test_the_machine_is_marked_for_the_other_job_across_accounts(world):
    """A second account with a private home cannot be looked into: the marks for the whole machine count."""
    fake, _ = world
    assert spare._ssh("one", spare.PLACE, "first", "1")[1].strip() == "ok"  # noqa: SLF001
    mine = fake / "machine" / f"orch-spare.{os.getuid()}"
    assert mine.is_dir()  # network reach looks for this
    (fake / "machine" / "orch-no-spare.4242").mkdir()  # made in the name of an account it is not of: no mark
    assert spare.look({"name": "one", "ssh": "one", "sessions": 2})["ok"] is True
    (fake / "machine" / f"orch-no-spare.{os.getuid()}").mkdir()  # another account gives network reach
    got = spare.look({"name": "one", "ssh": "one", "sessions": 2})
    assert got["ok"] is False and "kept for another job" in got["why"]


def test_no_session_without_the_mark(world):
    fake, _ = world
    (fake / "machine" / f"orch-spare.{os.getuid()}").touch()  # something else has the name
    rc, out, err = spare._ssh("one", spare.PLACE, "first", "1", "3")  # noqa: SLF001
    assert rc == 3 and "ok" not in out and "cannot be made" in err
    assert not (fake / "one" / "orch-spare" / "first").exists()


def test_the_other_job_turned_on_while_a_session_waits_for_its_place(world):
    fake, _ = world
    lock = fake / "one" / "orch-spare" / ".lock"
    lock.mkdir(parents=True)
    with ThreadPoolExecutor(1) as pool:
        got = pool.submit(spare._ssh, "one", spare.PLACE, "first", "1", "3")  # noqa: SLF001
        time.sleep(0.5)  # past its first look, now it waits
        (fake / "machine" / f"orch-no-spare.{os.getuid()}").mkdir()
        lock.rmdir()
        rc, _, err = got.result(20)
    assert rc == 3 and "kept for another job" in err
    assert not (fake / "machine" / f"orch-spare.{os.getuid()}").exists()  # it blocks nobody


def test_the_last_place_is_given_once(world):
    fake, _ = world
    assert spare._ssh("one", spare.PLACE, "first", "1")[1].strip() == "ok"  # noqa: SLF001
    assert spare._ssh("one", spare.PLACE, "second", "1")[1].strip() == "full"  # noqa: SLF001
    assert spare.look({"ssh": "one"})["sessions"] == 1
    old = time.time() - 3600  # a place nobody used (the start died): it ends by itself
    os.utime(fake / "one" / "orch-spare" / "first" / ".live", (old, old))
    assert spare.look({"ssh": "one"})["sessions"] == 0
    assert not (fake / "one" / "orch-spare" / ".lock").exists()


def test_not_started_from_here(world, monkeypatch, capfd, tmp_path):
    fake, repo = world
    (repo / "a.txt").write_text("not committed\n")
    assert start(fake, monkeypatch) == spare.RC_HOLD
    assert "changes that are not committed" in capfd.readouterr().err
    git(repo, "checkout", "-q", "a.txt")

    monkeypatch.setattr(spare, "HOME_MIN_MEM_GB", 1.0)
    monkeypatch.setattr(spare, "home_mem_gb", lambda: 0.4)
    assert start(fake, monkeypatch) == spare.RC_HOLD
    assert "only 0.4 GB of memory free" in capfd.readouterr().err
    monkeypatch.setattr(spare, "home_mem_gb", lambda: 64.0)

    from orch import limitstop

    ws = tmp_path / "ws"
    (ws / ".orch").mkdir(parents=True)
    monkeypatch.setenv("ORCH_ROOT", str(ws))
    monkeypatch.setattr(limitstop, "held_words", lambda root: "the usage limit is reached until 08:40")
    assert start(fake, monkeypatch) == spare.RC_HOLD
    assert "the usage limit is reached until 08:40" in capfd.readouterr().err
    monkeypatch.delenv("ORCH_ROOT")
    monkeypatch.setattr(limitstop, "held_words", lambda root: None)

    monkeypatch.delenv("SPARE_TEST_KEY", raising=False)
    assert start(fake, monkeypatch, "--env", "SPARE_TEST_KEY") == spare.RC_HOLD
    assert "it is not set here" in capfd.readouterr().err

    shutil.rmtree(fake / "one")
    shutil.rmtree(fake / "two")
    assert start(fake, monkeypatch) == spare.RC_HOLD
    assert "one: not reached" in capfd.readouterr().err
    assert not (fake / "seen").exists() and "tar -xf" not in (fake / "log").read_text()


def _tar(members: list[tuple[str, str | None]]) -> tarfile.TarFile:
    """(name, text) = a file, (name, None) with "a -> b" = a link."""
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w") as t:
        for name, text in members:
            if text is None:
                info = tarfile.TarInfo(name.split(" -> ")[0])
                info.type, info.linkname = tarfile.SYMTYPE, name.split(" -> ")[1]
                t.addfile(info)
            else:
                info = tarfile.TarInfo(name)
                info.size = len(text)
                t.addfile(info, io.BytesIO(text.encode()))
    raw.seek(0)
    return tarfile.open(fileobj=raw)


@pytest.mark.parametrize(
    "name",
    ["../up.txt", "/abs.txt", ".git/hooks/pre-commit", ".GIT/config", "sub/.git/config", "git~1/config",
     ".orch/tickets/t_1.json", "via/config"],
)  # fmt: skip
def test_what_comes_back_never_leaves_the_folder(tmp_path, name):
    dest = tmp_path / "dest"
    (dest / ".git").mkdir(parents=True)
    (dest / "via").symlink_to(".git")  # a link already here: never written through
    with pytest.raises((ValueError, tarfile.TarError)):
        spare._extract(_tar([(name, "x")]), dest)  # noqa: SLF001
    assert not (tmp_path / "up.txt").exists() and not any((dest / ".git").iterdir())


def test_a_link_is_replaced_never_followed(tmp_path):
    dest = tmp_path / "dest"
    dest.mkdir()
    (dest / "target.txt").write_text("keep")
    (dest / "name").symlink_to("target.txt")
    assert spare._extract(_tar([("name", "new")]), dest) == ["name"]  # noqa: SLF001
    assert (dest / "target.txt").read_text() == "keep" and not (dest / "name").is_symlink()
    with pytest.raises((ValueError, tarfile.TarError)):
        spare._extract(_tar([("out -> ../../elsewhere", None)]), dest)  # noqa: SLF001


def test_work_that_does_not_fit_stays_on_the_spare_computer(world, monkeypatch, capfd):
    fake, repo = world
    (fake / "agent.sh").write_text(
        "#!/bin/sh\nmkdir -p .orch && echo x > .orch/config.toml && git add -f .orch && git commit -qm bad\n"
    )
    before = git(repo, "rev-parse", "HEAD")
    assert start(fake, monkeypatch) == spare.RC_BACK
    err = capfd.readouterr().err
    assert (
        "not all of the session's work is here" in err
        and ".orch/config.toml" in err
        and "Next: look at it" in err
    )
    assert git(repo, "rev-parse", "HEAD") == before and not (repo / ".orch" / "config.toml").exists()
    assert len(list(fake.glob("*/orch-spare/job-*/tree/.orch/config.toml"))) == 1


def test_the_list_of_computers(world, capsys):
    assert [c["name"] for c in spare.load()[0]] == ["one", "two"]
    for bad in (
        {"name": "x", "ssh": "-oProxyCommand=id"},
        {"name": "X y", "ssh": "h"},
        {"name": "x", "ssh": "h", "sessions": 0},
    ):
        with pytest.raises(ValueError):
            spare.add(bad)
    assert spare.main(["list"]) == 0
    out = capsys.readouterr().out
    assert "one (one): has room · 0 of 1 sessions" in out and out.strip().splitlines()[-1].startswith(
        "Next: "
    )
    assert spare.main(["remove", "one"]) == 0 and [c["name"] for c in spare.load()[0]] == ["two"]
    spare.path().write_text('{"computers": [{"name": "ok", "ssh": "h"}, {"name": "Bad"}]}')
    got, notes = spare.load()
    assert [c["name"] for c in got] == ["ok"] and len(notes) == 1


def test_a_name_on_the_list_is_taken(world, capsys, monkeypatch):
    """ORCH-6918: the same short name again never replaces the address of the first computer."""
    from orch import msgtrust

    monkeypatch.setattr(msgtrust, "require_person", lambda *a, **kw: None)
    before = spare.path().read_bytes()
    assert spare.main(["add", "one", "another.example"]) == spare.RC_HOLD
    got = capsys.readouterr()
    assert "one is on the list already. Pick another name or remove it first." in got.err
    assert "Added" not in got.out and spare.path().read_bytes() == before


LEAKS = """#!/bin/sh
printf 'the key is %s' "$SPARE_TEST_KEY"; echo " and again"
printf '%s\\n' "$SPARE_TEST_KEY" >&2
case "$1" in
  print) ;;
  file) printf '%s\\n' "$SPARE_TEST_KEY" > leak.txt ;;
  message) echo x > a.txt && git commit -qam "note $SPARE_TEST_KEY" ;;
  out) printf '%s' "$SPARE_TEST_KEY" | base64 > .spare-out/report.md ;;
esac
"""


def _leak(world, monkeypatch, how: str) -> int:
    fake, _ = world
    (fake / "leaks.sh").write_text(LEAKS)
    monkeypatch.setenv("SPARE_TEST_KEY", "made-up-value-123456")
    monkeypatch.setattr(spare, "_stdin_bytes", lambda: b"")
    return spare.main(
        ["run", "--name", "job", "--env", "SPARE_TEST_KEY", "--", "sh", str(fake / "leaks.sh"), how]
    )


def test_a_passed_value_is_hidden_in_the_output(world, monkeypatch, capfd):
    assert _leak(world, monkeypatch, "print") == 0
    said = capfd.readouterr()
    assert "made-up-value-123456" not in said.out + said.err
    assert f"the key is {spare.HIDDEN} and again" in said.out
    assert spare.HIDDEN in said.err


@pytest.mark.parametrize("how", ["file", "message", "out"])
def test_work_that_holds_a_passed_value_is_thrown_away(world, monkeypatch, capfd, how):
    fake, repo = world
    before = git(repo, "rev-parse", "HEAD")

    assert _leak(world, monkeypatch, how) == spare.RC_KEY

    assert git(repo, "rev-parse", "HEAD") == before and git(repo, "status", "--porcelain") == ""
    assert not (repo / ".git" / "orch-spare").exists()
    assert not list((fake / "one" / "orch-spare").glob("job-*"))  # not left on the spare computer either
    err = capfd.readouterr().err
    assert "Replace that key" in err and "made-up-value-123456" not in err


def test_a_value_split_between_two_reads_is_still_hidden():
    value = b"made-up-value-123456"
    chunks = iter([b"start " + value[:7], value[7:] + b" end\n", b""])
    out = io.BytesIO()
    spare._relay(lambda _n: next(chunks), out, spare._needles([value.decode()]))
    assert out.getvalue() == b"start " + spare.HIDDEN.encode() + b" end\n"


def test_a_file_name_is_never_read_as_a_pattern(world, monkeypatch):
    fake, repo = world
    (fake / "agent.sh").write_text(
        "#!/bin/sh\necho x > '*' && git add -A && git commit -qm star && git rm -q -- ':(literal)*' &&"
        " git commit -qm gone\n"
    )
    (repo / "private.txt").write_text("mine\n")
    (repo / ".git" / "info" / "exclude").write_text("private.txt\n")

    assert start(fake, monkeypatch) == 0

    assert (repo / "a.txt").exists() and (repo / "dir" / "b.txt").exists()
    assert "private.txt" not in git(repo, "log", "--name-only", "--format=", "HEAD")


def test_old_job_folders_go_and_a_live_one_stays(world):
    base = Path(os.environ["FAKE_SSH"]) / "one" / "orch-spare"
    old, live, new = (base / n for n in ("gone-0a0a0a0a", "live-0b0b0b0b", "kept-0c0c0c0c"))
    for d in (old, live, new):
        d.mkdir(parents=True)
    (live / ".live").write_text(str(os.getpid()))
    past = time.time() - 6 * 86400
    for d in (old, live):
        os.utime(d, (past, past))

    c, _ = spare.pick([spare.clean_entry({"name": "one", "ssh": "one"})], "job-0d0d0d0d")

    assert c is not None and not old.exists() and live.exists() and new.exists()


def test_the_memory_of_this_computer_is_known():
    assert (spare.home_mem_gb() or 0) > 0


def test_a_compressed_answer_is_refused_and_no_login_is_lent(tmp_path):
    import tarfile

    (tmp_path / "f").write_text("x")
    for mode, ok in (("w", True), ("w:gz", False)):
        with tarfile.open(tmp_path / "t.tar", mode) as tar:
            tar.add(tmp_path / "f", "f")
        if ok:
            with spare._plain_tar(tmp_path / "t.tar") as tar:
                assert tar.getnames() == ["f"]
        else:
            with pytest.raises(tarfile.ReadError):
                spare._plain_tar(tmp_path / "t.tar")
    argv = spare.ssh_argv("one", "true")
    assert "ForwardAgent=no" in argv and "ClearAllForwardings=yes" in argv


@pytest.mark.parametrize(
    ("err", "says"),
    [
        ("ssh: Could not resolve hostname far-mac: Name or service not known", "typing mistake"),
        ("ssh: connect to host far-mac port 22: Connection refused", "on and awake"),
        ("no answer in 60 seconds", "on and awake"),
        ("person@far-mac: Permission denied (publickey,password).", "asks for a password"),
        ("No ED25519 host key is known for far-mac.\nHost key verification failed.", "say yes"),
        ("Host key for far-mac has changed and you have requested strict checking.", "Find out why"),
    ],
)
def test_a_computer_not_reached_says_what_to_look_at(err, says):
    text = spare.reach_help("far-mac", 255, err)
    assert says in text
    assert ("say yes" in text) == ("is known for" in err)  # a changed computer is never waved through


def test_one_that_was_reached_or_never_asked_gives_its_own_reason_only():
    assert spare.reach_help("far-mac", 3, "it is kept for another job") is None
    assert spare.reach_help("far-mac", 255, "ssh could not start (No such file)") is None


def test_whether_an_address_answers_writes_nothing_there(world):
    fake, _ = world
    assert spare.answers("one") and not spare.answers("nowhere")
    assert list((fake / "one").iterdir()) == []
