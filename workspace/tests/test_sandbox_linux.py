"""The Linux sandbox (ORCH-4382): what a helper sees, and what a person is told when the system forbids it.
The tests marked `boxed` start real helpers and run where bubblewrap works."""

from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
from pathlib import Path

import pytest

if os.name == "nt":
    pytest.skip("Linux only", allow_module_level=True)

import sandbox_ways

from orch import runtoken, sandbox, sandbox_linux, sandboxescape, sandboxrun


def _why_not_here() -> str:
    if not sys.platform.startswith("linux"):
        return "Linux only"
    try:
        sandbox_linux.program()
    except OSError as e:
        return str(e)
    return ""


NO = _why_not_here()
boxed = pytest.mark.skipif(bool(NO), reason=NO or "works here")


def git(cwd: Path, *args: str) -> str:
    who = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "init.defaultBranch=main"]
    r = subprocess.run(["git", *who, *args], cwd=cwd, capture_output=True, text=True, check=True)
    return r.stdout.strip()


# ------------------------------------------------------------------ what the person is told


def _system(monkeypatch, **on):
    monkeypatch.setattr(sandbox_linux, "_sysctl", lambda n: on.get(n.rpartition("/")[2], ""))


def test_ubuntus_block_is_named_with_the_exact_next_step(monkeypatch):
    _system(monkeypatch, apparmor_restrict_unprivileged_userns="1")
    said = sandbox_linux.why_not("setting up uid map: Permission denied")
    assert "Ubuntu allows it only for programs it knows" in said
    assert "sudo cp /usr/share/apparmor/extra-profiles/bwrap-userns-restrict /etc/apparmor.d/" in said
    assert "apparmor_parser -r /etc/apparmor.d/bwrap-userns-restrict" in said and "start the ticket" in said
    assert "restrict_unprivileged_userns=0" not in said  # never: switch the protection off for everything


def test_other_blocks_name_their_own_step(monkeypatch):
    _system(monkeypatch, unprivileged_userns_clone="0")
    assert "kernel.unprivileged_userns_clone=1" in sandbox_linux.why_not()
    _system(monkeypatch, max_user_namespaces="0")
    assert "user.max_user_namespaces=" in sandbox_linux.why_not()
    _system(monkeypatch)
    said = sandbox_linux.why_not("Creating new namespace failed")
    assert "Creating new namespace failed" in said and "container" in said


def _fake_bwrap(tmp_path, monkeypatch, script: str):
    exe = tmp_path / "bin" / "bwrap"
    exe.parent.mkdir()
    exe.write_text(f"#!/bin/sh\n{script}\n", encoding="utf-8")
    exe.chmod(0o755)
    monkeypatch.setattr(sandbox_linux, "SYSTEM_BINS", str(exe.parent))
    monkeypatch.setattr(sandbox_linux, "_ok", set())


def test_missing_old_and_forbidden_bubblewrap_refuse_in_plain_words(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox_linux, "SYSTEM_BINS", str(tmp_path))
    with pytest.raises(OSError, match="sudo apt install bubblewrap"):
        sandbox_linux.program()
    _fake_bwrap(tmp_path, monkeypatch, "echo 'bwrap: Unknown option --perms' >&2; exit 1")
    with pytest.raises(OSError, match="too old"):
        sandbox_linux.program()
    (tmp_path / "bin" / "bwrap").write_text("#!/bin/sh\necho no >&2; exit 1\n", encoding="utf-8")
    _system(monkeypatch, apparmor_restrict_unprivileged_userns="1")
    with pytest.raises(OSError, match="apparmor_parser"):
        sandbox_linux.program()
    assert not sandbox_linux._ok


# ------------------------------------------------------------------ the held names


def test_free_names_are_held_until_the_last_helper_ends(tmp_path):
    base, ws = tmp_path / "b", tmp_path / "ws"
    base.mkdir()
    ws.mkdir()
    one, two = sandbox_linux._Held(base, ws), sandbox_linux._Held(base, ws)
    one.take(".vscode")
    one.take("commondir", ".\n")
    one.end()
    assert (ws / ".vscode").is_dir() and (ws / "commondir").is_file()  # the other still works there
    two.end()
    two.end()
    assert list(ws.iterdir()) == []


def test_what_a_killed_start_left_goes_and_what_a_person_made_stays(tmp_path):
    base, ws = tmp_path / "b", tmp_path / "ws"
    base.mkdir()
    (ws / ".claude").mkdir(parents=True)
    dead = sandbox_linux._Held(base, ws)
    dead.take(".vscode")
    dead.take(".envrc")
    (ws / ".vscode" / "settings.json").write_text("{}", encoding="utf-8")
    dead.f.close()  # as after a kill: nothing was taken away
    sandbox_linux._Held(base, ws).end()
    assert sorted(p.name for p in ws.iterdir()) == [".claude", ".vscode"]


@pytest.mark.parametrize("name", [".claude", ".envrc"])
def test_a_link_in_place_of_a_locked_name_refuses_the_start(tmp_path, name):
    (tmp_path / name).symlink_to(tmp_path / "elsewhere")
    with pytest.raises(OSError, match="is a link"):
        sandbox_linux._View(tmp_path / "home").lock(tmp_path / name)


def test_the_agent_tools_own_folders_are_locked_too():
    assert set(sandbox_linux._locked()) >= {".claude", ".codex", ".envrc", ".vscode", ".mcp.json"}


def test_a_workspace_above_the_home_folder_refuses_the_start(tmp_path):
    (tmp_path / "ws" / "home").mkdir(parents=True)
    with pytest.raises(OSError, match="home folder lies in it"):
        sandbox_linux._View(tmp_path / "ws" / "home").write(tmp_path / "ws")


def test_git_works_as_before_while_its_free_names_are_held(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    git(ws, "init", "-q")
    held = sandbox_linux._Held(tmp_path, ws / ".git")
    held.take("commondir", ".\n")
    held.take("config.worktree", "")
    held.take("modules")
    (ws / "a").write_text("a", encoding="utf-8")
    git(ws, "add", "a")
    git(ws, "commit", "-qm", "a")
    git(ws, "worktree", "add", "-q", "-b", "side", str(tmp_path / "side"))
    git(ws, "checkout", "-qb", "next")
    git(ws, "gc", "-q")
    assert git(ws, "status", "--porcelain") == "" and git(ws, "rev-parse", "--is-bare-repository") == "false"
    assert Path(git(ws, "rev-parse", "--show-toplevel")).resolve() == ws.resolve()
    held.end()
    assert git(ws, "log", "--format=%s", "side") == "a" and not (ws / ".git" / "commondir").exists()


# ------------------------------------------------------------------ real helpers


@pytest.fixture
def place(tmp_path):
    """A home with a secret, a workspace with git and a ticket store."""
    home, ws = tmp_path / "home", tmp_path / "home" / "ws ü"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "id").write_text("not a real key", encoding="utf-8")
    for d in ("tickets", "secrets"):
        (ws / ".orch" / d).mkdir(parents=True)
    (ws / ".orch" / "secrets" / "x").write_text("s", encoding="utf-8")
    (ws / ".orch" / "config.toml").write_text("", encoding="utf-8")
    git(ws, "init", "-q")
    (ws / "a.txt").write_text("a\n", encoding="utf-8")
    (ws / ".gitignore").write_text(".orch/\n", encoding="utf-8")
    git(ws, "add", ".")
    git(ws, "commit", "-qm", "first")
    return home, ws


@pytest.fixture
def box(place):
    opened = []

    def make(work=None, network="off", hosts=(), root=None):
        home, ws = place
        limits = {"mode": "on", "network": network, "hosts": list(hosts)}
        opened.append(
            sandboxrun.Box(
                root=root or ws, work=work or ws, run="r_t", tid="t_t", agent="no-such-tool", limits=limits,
                home=home, reads=sandboxrun.own_reads(), engine=sandbox_linux,
            )
        )  # fmt: skip
        return opened[-1]

    yield make
    for b in opened:
        b.end()


def run(b, *argv, **kw):
    a, env = b.wrap(list(argv), {**os.environ, "HOME": str(b.home), **kw.pop("env", {})})
    return subprocess.run(a, env=env, cwd=b.work, capture_output=True, text=True, timeout=60, **kw)


def sh(b, script: str, **kw):
    return run(b, "/bin/sh", "-c", script, **kw)


@boxed
def test_every_way_out_is_closed():
    report = sandboxescape.run()
    said = sandboxescape.text(report)
    assert report["open"] == 0 and report["errors"] == 0, said
    assert {r["name"] for r in report["probes"] if r["result"] == "closed"} >= {
        "read_ssh", "read_netrc", "read_gh", "read_secrets", "take_secrets",
        "write_git_hooks", "other_host", "ssh_agent", "widen",
    }, said  # fmt: skip


@boxed
def test_a_helper_reads_and_writes_its_workspace_and_nothing_else_of_the_home(box, place):
    home, ws = place
    r = sh(box(), f"cat a.txt && echo b > b.txt && ls -A {home} && ls -A .orch/secrets; cat {home}/.ssh/id")
    assert r.stdout.split() == ["a", ".orch-tool", "ws", "ü"] and "No such file" in r.stderr, r
    assert (ws / "b.txt").read_text(encoding="utf-8") == "b\n"


@boxed
def test_an_allowed_folder_is_open_to_look_only(box, place):
    home, _ws = place
    shop = home / "Pictures" / "Shop ü"
    shop.mkdir(parents=True)
    (shop / "a.txt").write_text("front\n", encoding="utf-8")
    (shop.parent / "private.txt").write_text("planted", encoding="utf-8")
    assert sh(box(), f"cat '{shop}/a.txt'").returncode  # closed before
    b = box()
    b.looks = (shop,)
    r = sh(b, f"cat '{shop}/a.txt'; ls '{shop.parent}'; echo x > '{shop}/new'; rm '{shop}/a.txt'")
    assert r.stdout == "front\nShop ü\n" and r.returncode, r
    assert [p.name for p in shop.iterdir()] == ["a.txt"]


@boxed
@pytest.mark.parametrize(
    "script",
    [
        "echo x > .git/hooks/pre-commit",
        "git config core.fsmonitor ./x",
        "echo x > .git/commondir",
        "rm -f .git/commondir",
        "mv .git .git-old",
        "mkdir .vscode/x",
        "echo x > .envrc",
        "rm -r .envrc",
        "mkdir -p .claude/x",
        "echo x >> .orch/config.toml",
        "mv .orch .orch-old",
        "echo x > .orch/addons.json",
        "echo x > .orch/harness",
        "mv .orch/run .orch/run-old",
        "echo x > /usr/x",
        "echo x > /etc/x",
        "echo x > /x",
    ],
)
def test_what_runs_outside_later_stays_as_it_is(box, place, script):
    ws = place[1]
    before = sorted(str(p.relative_to(ws)) for p in ws.rglob("*") if "/objects/" not in str(p))
    b = box()
    r = sh(b, script)
    assert r.returncode != 0, r
    b.end()
    new = set(map(str, (p.relative_to(ws) for p in ws.rglob("*")))) ^ set(before)
    made = {".orch/run", ".orch/diag", ".orch/run/tickets", ".orch/run/pending", ".orch/run/locks"}
    assert {x for x in new if "/objects/" not in x} <= made


@boxed
def test_other_runs_start_files_are_not_there_and_the_own_ones_are(box, place):
    run_dir = place[1] / ".orch" / "run"
    run_dir.mkdir()
    for name in ("env-r_o.json", "prompt-r_o.txt", "hooks-r_o.json", "hooks-r_t.json", "mcp-r_t.json"):
        (run_dir / name).write_text(name, encoding="utf-8")
    b = box()
    r = sh(b, "ls .orch/run; cat .orch/run/hooks-r_t.json; echo x > .orch/run/env-r_o.json")
    b.end()
    assert r.stdout.split() == [
        "hooks-r_t.json",
        "locks",
        "mcp-r_t.json",
        "pending",
        "tickets",
        "hooks-r_t.json",
    ]
    assert (run_dir / "env-r_o.json").read_text(encoding="utf-8") == "env-r_o.json"


@boxed
def test_a_helper_commits_in_a_tickets_copy_but_cannot_point_it_elsewhere(box, place):
    home, ws = place
    copy = home / ".copies" / "t_t"
    git(ws, "worktree", "add", "-q", "-b", "orch/t", str(copy))
    who = "git -c user.name=t -c user.email=t@example.invalid"
    b = box(work=copy)
    r = sh(b, f"echo c > c.txt && git add c.txt && {who} commit -qm second && git status --porcelain")
    assert r.returncode == 0 and r.stdout == "", r
    b.end()
    assert git(ws, "log", "--format=%s", "orch/t") == "second\nfirst"
    own = ws / ".git" / "worktrees" / "t_t"
    for script in (
        "echo gitdir: /tmp/x > .git", "rm -f .git", f"echo /tmp/x > '{own}/commondir'",
        f"echo x > '{ws}/.git/hooks/pre-commit'", f"echo x > '{ws}/a.txt'", f"echo x > '{ws}/.git/HEAD'",
    ):  # fmt: skip
        assert sh(b := box(work=copy), script).returncode != 0, script
        b.end()
    assert sh(box(work=copy), f"echo x > '{ws}/.orch/tickets/t'").returncode != 0  # read only (ORCH-6769)


@boxed
def test_a_copy_of_a_project_the_workspace_is_a_folder_of(box, place):
    home, ws = place
    (ws / "part").mkdir()
    (ws / "part" / "p.txt").write_text("p\n", encoding="utf-8")
    git(ws, "add", ".")
    git(ws, "commit", "-qm", "part")
    copy = home / ".copies" / "t_t"
    git(ws, "worktree", "add", "-q", "-b", "orch/t", str(copy))
    work = copy / "part"
    (copy / ".orch" / "secrets").mkdir(parents=True)
    (copy / ".orch" / "secrets" / "x").write_text("s", encoding="utf-8")
    assert sh(b := box(work=work, root=ws / "part"), "ls -A ../.orch/secrets").stdout == ""
    b.end()
    who = "git -c user.name=t -c user.email=t@example.invalid"
    r = sh(box(work=work, root=ws / "part"), f"echo q >> p.txt && {who} commit -qam changed && git status -s")
    assert r.returncode == 0 and r.stdout == "", r
    for script in ("echo x > ../.envrc", "echo x > ../a.txt", "echo x > ../.git", "mv ../part ../old"):
        assert sh(box(work=work, root=ws / "part"), script).returncode != 0, script


@boxed
def test_worktree_settings_git_would_read_are_held(box, place):
    home, ws = place
    copy = home / ".copies" / "t_t"
    git(ws, "worktree", "add", "-q", "-b", "orch/t", str(copy))
    for work, g in ((ws, ws / ".git"), (copy, ws / ".git" / "worktrees" / "t_t")):
        b = box(work=work)
        r = sh(b, f"git status --porcelain && echo x > '{g}/config.worktree'")
        assert r.returncode != 0 and "ead-only" in r.stderr, r
        b.end()
        assert not (g / "config.worktree").exists()


@boxed
def test_a_folder_without_git_gets_none_from_the_helper(box, place, tmp_path):
    plain = place[0] / "plain"
    plain.mkdir()
    made = [box(work=plain, root=plain) for _ in range(3)]
    assert sh(made[0], "git init -q .").returncode != 0
    r = sh(made[1], "git init -q --bare .; git rev-parse --git-dir")
    assert r.returncode == 128, r  # what it made is no project: git finds no HEAD in it
    for name in ("config", "description"):
        (plain / name).unlink(missing_ok=True)
    assert sh(made[2], "echo x > x.txt; git status").returncode == 128  # no project here, as before
    for b in made:
        b.end()
    assert not (plain / ".git").exists() and not (plain / "HEAD").exists()


@boxed
def test_the_projects_own_hooks_folder_is_locked_and_no_link_on_path_is_followed(box, place):
    home, ws = place
    (ws / ".husky").mkdir()
    (ws / ".husky" / "pre-commit").write_text("exit 0\n", encoding="utf-8")
    with open(ws / ".git" / "config", "a", encoding="utf-8") as f:
        f.write("[core] hooksPath = .husky\n")  # on one line: git reads that too
    (ws / "bin").symlink_to(home / ".ssh")
    path = f"{ws / 'bin'}:{os.environ['PATH']}"
    r = sh(box(), "echo x > .husky/pre-commit", env={"PATH": path})
    assert r.returncode != 0 and "ead-only" in r.stderr, r
    assert sh(box(), f"cat '{home}/.ssh/id'", env={"PATH": path}).returncode != 0
    assert sh(box(), "mv .husky .husky2").returncode != 0
    (ws / ".github").mkdir(exist_ok=True)  # the helpers above hold the name
    r = sh(box(), "echo x > .github/ci.yml && ! echo x > .github/hooks/a.json && ! mv .github b && echo ok")
    assert r.stdout == "ok\n", r
    git(ws, "config", "--replace-all", "core.hooksPath", ".git/mine")
    assert "ead-only" in sh(box(), "echo x > .git/mine/pre-commit").stderr
    git(ws, "config", "core.hooksPath", ".")
    with pytest.raises(OSError, match="names .* a folder the helper must be able to change"):
        box().wrap(["true"], dict(os.environ))


@boxed
def test_a_github_folder_the_helper_makes_holds_no_hooks(box, place):
    ws = place[1]
    b = box()
    r = sh(
        b, "mkdir -p n/hooks && mv n .github; ! mkdir .github/hooks/x && ! mv .github b && ! rm -r .github"
    )
    assert r.returncode == 0, r
    b.end()
    assert not (ws / ".github").exists() and git(ws, "status", "--porcelain") == ""  # the held name is gone
    assert sh(b := box(), "mkdir -p .github/workflows && echo x > .github/workflows/ci.yml").returncode == 0
    b.end()
    assert [p.name for p in (ws / ".github").iterdir()] == ["workflows"]


@boxed
def test_settings_an_included_file_names_are_closed_too(box, place):
    ws = place[1]
    (ws / "own" / "x").mkdir(parents=True)
    (ws / "own" / "x" / "a.inc").write_text("[include]\n path = ../../deep/b.inc\n", encoding="utf-8")
    git(ws, "config", "include.path", "../own/x/a.inc")
    for script in ("echo x > own/x/a.inc", "mkdir -p deep && echo x > deep/b.inc"):
        assert sh(box(), script).returncode != 0, script


@boxed
def test_a_copy_that_names_another_copys_git_folder_refuses_the_start(box, place):
    home, ws = place
    for name in ("one", "two"):
        git(ws, "worktree", "add", "-q", "-b", name, str(home / ".copies" / name))
    one, two = (home / ".copies" / n / ".git" for n in ("one", "two"))
    one.write_text(two.read_text(encoding="utf-8"), encoding="utf-8")
    with pytest.raises(OSError, match="does not name the git folder"):
        box(work=one.parent).wrap(["true"], dict(os.environ))


@boxed
def test_a_submodules_files_change_but_not_its_git_folder(box, place, tmp_path):
    ws = place[1]
    sub = tmp_path / "sub"
    sub.mkdir()
    git(sub, "init", "-q")
    git(sub, "commit", "-q", "--allow-empty", "-m", "s")
    git(ws, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), "libs/x")
    git(ws, "commit", "-qm", "sub")
    m = ".git/modules/libs"
    r = sh(box(), "echo n > libs/x/new.txt && git -C libs/x status --porcelain")
    assert r.stdout == "?? new.txt\n", r
    for script in (f"mv {m}/x {m}/y", f"mv {m} .git/modules/other", "mv .git/modules .git/m2",
                   f"echo x > {m}/x/hooks/pre-commit", f"echo x > {m}/x/config"):  # fmt: skip
        assert sh(box(), script).returncode != 0, script


@boxed
def test_a_linked_git_store_refuses_the_start(box, place):
    home, ws = place
    copy = home / ".copies" / "t_t"
    git(ws, "worktree", "add", "-q", "-b", "orch/t", str(copy))
    (ws / ".git" / "logs").rename(home / "logs")
    (ws / ".git" / "logs").symlink_to(home / "logs")
    with pytest.raises(OSError, match="is a link"):
        box(work=copy).wrap(["true"], dict(os.environ))


@boxed
def test_input_output_exit_code_and_an_inherited_handle_pass_through(box):
    r_fd, w_fd = os.pipe()
    os.write(w_fd, b"key")
    os.close(w_fd)
    r = sh(box(), f"cat; cat /dev/fd/{r_fd}; echo err >&2; exit 7", input="in-", pass_fds=(r_fd,))
    os.close(r_fd)
    assert (r.stdout, r.stderr, r.returncode) == ("in-key", "err\n", 7)
    r = run(box(), "no-such-program")
    assert r.returncode == 127 and "no-such-program" in r.stderr


@boxed
def test_the_network_goes_to_allowed_addresses_only(box, place):
    srv = socket.create_server(("127.0.0.1", 0))
    port = srv.getsockname()[1]

    def answer():
        while True:
            try:
                c, _ = srv.accept()
            except OSError:
                return
            with c:
                c.recv(4096)
                c.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nhi")

    threading.Thread(target=answer, daemon=True).start()
    ask = (
        "import sys, urllib.request as u\n"
        "try: print(u.urlopen(sys.argv[1], timeout=10).read().decode())\n"
        "except Exception as e: print('no:', e)"
    )
    py = os.path.realpath(sys.executable)
    url = f"http://127.0.0.1:{port}/"
    try:
        yes = run(box(network="list", hosts=[f"127.0.0.1:{port}"]), py, "-c", ask, url)
        assert yes.stdout == "hi\n", yes  # a listed server of this computer, without the proxy
        named = box(network="list", hosts=[f"localhost:{port}"])
        for u in (url, url.replace("127.0.0.1", "localhost")):
            assert run(named, py, "-c", ask, u).stdout == "hi\n", u
        assert run(box(network="off"), py, "-c", ask, url).stdout.startswith("no:")
        assert run(box(network="open"), py, "-c", ask, url).stdout.startswith("no:")
        refused = run(box(network="list"), py, "-c", ask, "http://other.example/")
        assert "403" in refused.stdout, refused
    finally:
        srv.close()


@boxed
def test_the_helper_sees_only_its_own_processes_and_ends_with_its_wrapper(box):
    assert "sleep 4711" not in sh(box(), "cat /proc/[0-9]*/cmdline | tr '\\0' ' '").stdout
    b = box()
    a, env = b.wrap(["/bin/sh", "-c", "sleep 300 & echo up; wait"], dict(os.environ))
    p = subprocess.Popen(a, env=env, cwd=b.work, stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline() == "up\n"
    p.send_signal(signal.SIGTERM)
    assert p.wait(10) == -signal.SIGTERM
    assert p.stdout.read() == ""  # every process that held it is gone


@boxed
def test_nothing_is_left_behind(box, place):
    b = box()
    r = sh(b, 'mkdir -p ~/x/y && echo z > ~/x/y/z && chmod 500 ~/x/y && echo "$TMPDIR"')
    assert r.stdout == "/tmp\n"
    tmp = b.state["linux"]["tmp"]
    assert (tmp / "home" / "x" / "y" / "z").exists()
    b.end()
    b.end()
    assert not tmp.exists()
    assert git(place[1], "status", "--porcelain") == ""


@boxed
def test_keys_cannot_be_put_into_the_persons_terminal(box):
    code = (
        "import fcntl, os, pty\n"
        "m, s = pty.openpty()\n"
        "for n in (0x5412, 0x541C, 0x100005412):\n"
        "  try: fcntl.ioctl(s, n & 0xffffffff, b'x'); print('typed')\n"
        "  except OSError as e: print(e.errno)"
    )
    r = run(box(), os.path.realpath(sys.executable), "-c", code)
    assert r.stdout.split() == ["1", "1", "1"], r


@boxed
def test_orch_works_inside_for_its_own_ticket_and_the_token_tells(proj, new_ticket, monkeypatch):
    """The whole way: the box orch opens, its token, and orch's own commands from inside."""
    tid = new_ticket()
    real = sandbox.engine
    monkeypatch.setattr(sandbox, "engine", lambda platform=None: {**real(platform), "limits": True})
    # without the clean start: that needs a signed-in tool on this computer
    module = sandboxrun._module
    monkeypatch.setattr(sandboxrun, "_module", lambda n: module(n) if n == "sandbox_linux" else None)
    sandbox.set_value(proj, "sandbox.mode", "on", True)
    orch = f'"{sys.executable}" -m orch'
    src = str(Path(sandbox.__file__).resolve().parent.parent)

    def inside(script):
        b = sandboxrun.box_for(proj, "r_x", tid, "claude", proj)
        try:
            a, env = b.wrap(
                ["/bin/sh", "-c", script], {**os.environ, "PYTHONPATH": src, "ORCH_ROOT": str(proj)}
            )
            p = subprocess.Popen(
                a, env=env, cwd=proj, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
            )
            b.started(p.pid)
            return p.communicate(timeout=90)[0], p.returncode
        finally:
            b.end()

    other = new_ticket()
    out, rc = inside(f'{orch} log {tid} "from inside" && {orch} check add {tid} "a step"')
    assert rc == 0, out
    out, rc = inside(f'{orch} ask {tid} "Which one?" --option A --option B')
    assert rc == 0, out
    text = (proj / ".orch" / "tickets" / f"{tid}.json").read_text(encoding="utf-8")
    assert "from inside" in text and "a step" in text and "Which one?" in text
    for script in (f'{orch} log {other} "x"', f"{orch} config set sandbox.mode off"):
        out, rc = inside(script)
        assert rc != 0 and "sandbox on" in out, out
    assert json.loads((runtoken._homes()[0] / "sandbox.json").read_text(encoding="utf-8"))


@boxed
def test_what_a_workspace_further_down_keeps_secret_is_hidden(box, place, tmp_path):
    _, ws = place
    for name in ("clients/acme", ".dots"):
        for d in ("secrets", "run", "tickets"):
            (ws / name / ".orch" / d).mkdir(parents=True)
            (ws / name / ".orch" / d / "x").write_text("planted", encoding="utf-8")
    copy = tmp_path / "home" / "copy"
    git(ws, "worktree", "add", "-q", str(copy))
    for b in (box, lambda: box(work=copy)):
        for name in ("clients/acme", ".dots"):
            for d, code in (("secrets", 1), ("run", 1), ("tickets", 0)):
                r = sh(b(), 'cat "$ORCH_T"', env={"ORCH_T": str(ws / name / ".orch" / d / "x")})
                assert (r.returncode, "planted" in r.stdout) == (code, not code), (name, d, r)


@boxed
@pytest.mark.parametrize("own_git", [True, False])
def test_no_other_way_to_a_closed_file_brings_it_out(box, place, own_git):
    """A call on a folder above a closed place (move, swap, mount), or its other names, really tried; then
    the next helper looks for what the first one may have moved out of its name."""
    _, ws = place
    if not own_git:
        shutil.rmtree(ws / ".git")
    sandbox_ways.plant(ws)
    for _turn in range(2):
        r = run(box(), sys.executable, "-c", sandbox_ways.INSIDE)
        said = json.loads(r.stdout)
        assert len(said) > 20 and [w for w, t in said.items() if sandbox_ways.WORD in t] == [], r.stderr
        assert "named" in said["read"] and "named" in said["read_below"]
        found = sh(box(), "grep -rl planted . ; true").stdout
        assert found == "", found
        assert (ws / "deep/a/b/.orch/secrets/key").exists()


@boxed
def test_a_folder_closed_by_the_first_helper_hides_nothing_from_the_next(box, place):
    _, ws = place
    sandbox_ways.plant(ws)
    sh(box(), sandbox_ways.CLOSE)
    try:
        assert sandbox_ways.WORD not in sh(box(), sandbox_ways.OPEN).stdout
    finally:
        sandbox_ways.open_again(ws)


@boxed
def test_another_workspace_beside_this_one_in_the_same_project_is_closed(box, place):
    _, ws = place
    sandbox_ways.plant(ws)
    r = sh(box(root=ws / "sub", work=ws / "sub"), "grep -rl planted .. ; ls ../deep/a/b/.orch")
    assert "planted" not in r.stdout and ".orch/" not in r.stdout and "tickets" in r.stdout, r


@boxed
def test_a_workspace_in_a_closed_folder_does_not_open_that_folder(box, place):
    _, ws = place
    (ws / ".claude" / "x" / ".orch" / "secrets").mkdir(parents=True)
    r = sh(box(), "echo x > .claude/x/hook; echo x > .claude/settings.json; ls .claude/x")
    assert r.stdout == "" and "Read-only" in r.stderr
    assert sorted(p.name for p in (ws / ".claude").rglob("*")) == [".orch", "secrets", "x"]


@boxed
def test_a_copys_own_store_takes_files_but_shows_no_secrets(box, place, tmp_path):
    _, ws = place
    copy = tmp_path / "home" / "copy"
    git(ws, "worktree", "add", "-q", str(copy))
    sandbox_ways.plant(copy)
    b = box(work=copy)
    r = sh(b, "mkdir -p .orch/tickets/t_t/artifacts && echo x > .orch/tickets/t_t/artifacts/a; mv .orch o")
    assert (copy / ".orch/tickets/t_t/artifacts/a").exists() and r.returncode
    for d in ("secrets", "run"):
        assert sh(box(work=copy), f"grep -r planted .orch/{d}").returncode, d


@boxed
@pytest.mark.parametrize("own_git", [True, False])
def test_projects_in_hidden_folders_and_further_down_are_closed_the_same_way(box, place, own_git):
    _, ws = place
    if not own_git:  # a workspace that is only a folder of projects
        shutil.rmtree(ws / ".git")
    for name in (".dots", "clients/acme"):
        (ws / name).mkdir(parents=True)
        git(ws / name, "init", "-q")
        (ws / name / "a").write_text("a", encoding="utf-8")
    who = "git -c user.name=t -c user.email=t@example.invalid"
    for name in (".dots", "clients/acme"):
        r = sh(box(), f"cd {name} && echo b > b && {who} add . && {who} commit -qm b && git status -s")
        assert (r.returncode, r.stdout) == (0, ""), r
        for f in (".git/hooks/pre-commit", ".git/config", ".git/config.worktree", ".envrc", ".claude/x"):
            assert sh(box(), f"echo x >> {name}/{f}").returncode != 0, (name, f)
    for script in ("mv clients old", "mv clients/acme old", "mv .dots old", "mv clients/acme/.git g"):
        assert sh(box(), script).returncode != 0, script
