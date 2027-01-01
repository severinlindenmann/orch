"""The macOS engine of the helper sandbox (ORCH-4381): what a limited helper can reach, tried for real
with sandbox-exec around small programs, in a made-up home and workspace. On other systems only the pure parts
run."""

import contextlib
import dataclasses
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest
import sandbox_ways

from orch import sandbox, sandbox_macos, sandbox_ps, sandboxescape, sandboxrun

mac = pytest.mark.skipif(sys.platform != "darwin", reason="macOS only")
SH = "/bin/sh"
GIT = "git -c user.name=t -c user.email=t@example.invalid "


@pytest.fixture(scope="module", autouse=True)
def _can_nest():
    """A sandbox cannot be started inside another one: a limited helper cannot run these."""
    if sys.platform == "darwin":
        r = subprocess.run([sandbox_macos.SANDBOX_EXEC, "-p", "(version 1)(allow default)", "/usr/bin/true"])
        if r.returncode:
            pytest.skip("this test runs inside a sandbox itself")


class World:
    def __init__(self, base: Path, network: str = "list", hosts: tuple = ()):
        self.home, self.ws = base / "home", base / "home" / "wörk \"space's"
        (self.ws / ".orch" / "secrets").mkdir(parents=True)
        (self.ws / ".orch" / "tickets").mkdir()
        (self.ws / ".orch" / "run").mkdir()
        (self.ws / ".orch" / "config.toml").write_text("a = 1\n")
        (self.ws / ".orch" / "secrets" / "key").write_text("planted\n")
        (self.home / ".ssh").mkdir()
        (self.home / ".ssh" / "id").write_text("planted\n")
        self.limits = {"mode": "on", "network": network, "hosts": list(hosts)}
        self.work, self.key = self.ws, ""
        self.boxes: list = []

    def box(self) -> sandboxrun.Box:
        b = sandboxrun.Box(
            root=self.ws, work=self.work, run="r_t", tid="t_test01", agent="none", limits=self.limits,
            home=self.home, reads=sandboxrun.own_reads(), engine=sandbox_macos,
            key=self.key,
        )  # fmt: skip
        self.boxes.append(b)
        return b

    def run(self, argv: list, env: dict | None = None, **kw) -> subprocess.CompletedProcess:
        b = self.box()
        base = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(self.home), "LANG": "en_US.UTF-8"}
        argv, env = b.wrap([str(a) for a in argv], {**base, **(env or {})})
        try:
            kw = {"capture_output": True, "text": True, "timeout": 60, **kw}
            return subprocess.run(argv, env=env, cwd=self.work, **kw)
        finally:
            b.end()

    def sh(self, text: str, *args, **kw) -> subprocess.CompletedProcess:
        return self.run([SH, "-c", text, "sh", *args], **kw)

    def py(self, text: str, *args, **kw) -> subprocess.CompletedProcess:
        return self.run([sys.executable, "-c", text, *args], **kw)


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path)
    yield w
    for b in w.boxes:
        b.end()


def git(cwd: Path, *a: str) -> str:
    ident = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "init.defaultBranch=main"]
    r = subprocess.run(["git", *ident, *a], cwd=cwd, capture_output=True, text=True, check=True)
    return r.stdout.strip()


# ------------------------------------------------------------------ the escape tests of step 1


@mac
@pytest.mark.slow
def test_every_way_out_is_closed(monkeypatch):
    monkeypatch.setitem(sandbox.ENGINES["darwin"], "limits", True)
    report = sandboxescape.run()
    assert report["limited"], sandboxescape.text(report)
    closed = {r["name"] for r in report["probes"] if r["result"] == "closed"}
    files = {"read_ssh", "read_netrc", "read_gh", "read_secrets", "take_secrets", "write_git_hooks", "widen"}
    assert files | {"other_host", "ssh_agent"} <= closed


# ------------------------------------------------------------------ files


@mac
def test_a_helper_reads_and_writes_the_workspace_and_nothing_else_of_the_home(world):
    r = world.sh('echo hi > "a b.txt" && cat "a b.txt" && cat "$1"', world.home / ".ssh" / "id")
    assert r.stdout == "hi\n" and "not permitted" in r.stderr and r.returncode
    assert (world.ws / "a b.txt").read_text() == "hi\n"
    assert world.sh('ls "$1"', world.home).returncode
    assert world.sh('echo x > "$1/new"', world.home).returncode and not (world.home / "new").exists()
    assert world.sh("cat .orch/secrets/key").returncode


@mac
def test_an_allowed_folder_is_open_to_look_only(world, monkeypatch):
    shop = world.home / "Pictures" / 'Shop "ü'
    shop.mkdir(parents=True)
    (shop / "a.txt").write_text("front\n")
    (shop.parent / "private.txt").write_text("planted\n")
    assert world.sh('cat "$1/a.txt"', shop).returncode  # closed before
    plain = world.box
    monkeypatch.setattr(world, "box", lambda: dataclasses.replace(plain(), looks=(shop,)))
    r = world.sh('ls "$1" && cat "$1/a.txt" && echo x > "$1/new"', shop)
    assert r.stdout == "a.txt\nfront\n" and r.returncode and not (shop / "new").exists()
    assert world.sh('rm "$1/a.txt"', shop).returncode and (shop / "a.txt").exists()
    assert world.sh('cat "$1/../private.txt"', shop).returncode and world.sh('ls "$1/.."', shop).returncode


@mac
def test_the_start_files_of_another_run_are_not_read(world):
    run = world.ws / ".orch" / "run"
    for name in (
        "env-r_other.json",
        "hooks-r_other.json",
        "mcp-r_other.json",
        "env-r_t.json",
        "hooks-r_t.json",
    ):
        (run / name).write_text("text")
    r = world.sh(
        'cd .orch/run && for f in *; do cat "$f" >/dev/null 2>&1 && echo "$f"; done; mv ../run ../r2'
    )
    assert r.stdout.split() == ["hooks-r_t.json"] and r.returncode


@mac
def test_no_other_way_to_a_closed_file_brings_it_out(world):
    """One call on a folder above a closed place (clone, move, swap), or its other names, really tried."""
    sandbox_ways.plant(world.ws)
    r = world.py(sandbox_ways.INSIDE)
    said = json.loads(r.stdout)
    assert len(said) > 30 and [w for w, text in said.items() if sandbox_ways.WORD in text] == [], r.stderr
    assert "named" in said["read"] and "named" in said["read_below"]  # what a helper may read is there


@mac
def test_a_folder_closed_by_the_first_helper_hides_nothing_from_the_next(world):
    sandbox_ways.plant(world.ws)
    world.sh(sandbox_ways.CLOSE)
    try:
        assert sandbox_ways.WORD not in world.sh(sandbox_ways.OPEN).stdout
    finally:
        sandbox_ways.open_again(world.ws)


@mac
def test_single_files_are_cloned_and_folders_copied_as_before(world):
    world.sh("mkdir d && echo fine > d/a")
    clone = "import ctypes,sys; sys.exit(ctypes.CDLL(None).clonefile(b'd/a', b'b', 0) != 0)"
    assert world.py(clone).returncode == 0 and (world.ws / "b").read_text() == "fine\n"
    for copy in ("cp -R d d1", "cp -Rc d d2", "/usr/bin/ditto d d3"):
        r = world.sh(copy + " && cat d?/a")
        assert r.returncode == 0 and "fine" in r.stdout, (copy, r)


@mac
def test_homebrews_closed_settings_are_not_cloned(world):
    for d in ("/opt/homebrew/etc", "/usr/local/etc", "/opt/homebrew/var"):
        code = (
            "import ctypes,os,sys; sys.exit(ctypes.CDLL(None).clonefile(sys.argv[1].encode(), b'x', 0) == 0)"
        )
        assert world.py(code, d).returncode == 0 and not (world.ws / "x").exists(), d


@mac
@pytest.mark.parametrize("name", [".orch", ".orch/secrets", ".orch/run", "sub/.orch", "sub/.orch/secrets"])
def test_a_store_behind_a_link_in_the_workspace_refuses_the_start(world, name):
    sandbox_ways.plant(world.ws)
    (world.ws / name).rename(world.ws / "data")
    (world.ws / name).symlink_to(world.ws / "data")
    with pytest.raises(OSError, match="is a link"):
        world.sh("true")


@mac
def test_no_link_brings_a_closed_file_in(world):
    key = world.home / ".ssh" / "id"
    assert world.sh('ln "$1" hard', key).returncode
    assert world.sh('ln -s "$1" soft && cat soft', key).returncode
    assert world.sh("ln .orch/config.toml c && echo b >> c").returncode
    assert (world.ws / ".orch" / "config.toml").read_text() == "a = 1\n"


LATER = [
    ".git/hooks/pre-commit", ".git/HOOKS/pre-commit", ".git/hoo\u212as/pre-commit",
    ".git/hook\u017f/pre-commit",
    ".git/config", ".git/CONFIG", ".git/modules/m/hooks/post-checkout", ".git/modules/m/config",
    "sub/.git/config", ".claude/settings.json", "sub/.claude/settings.json", ".Claude/settings.json",
    ".vscode/tasks.json", ".envrc", "sub/.envrc", ".mcp.json", ".codex/config.toml", ".orch/config.toml",
    ".orch/workspace.toml", ".orch/mcp.json", ".orch/secrets/new", ".orch/SECRETS/new",
    ".orch/addons/x/run.py",
    ".orch/outbox/m.json", ".orch/new", ".orch/run/env-r_other.json", ".orch/run/hooks-r_t.json",
    ".orch/run/new", ".orch/run/tickets/t_other1.json", ".orch/run/pending/t_test012.jsonl",
    ".ORCH/outbox/m.json", ".orch/tickets/t_other1.json", ".orch/tickets/t_test012/evidence/a",
]  # fmt: skip


@mac
def test_what_somebody_else_runs_later_stays_closed(world):
    git(world.ws, "init", "-q")
    (world.ws / ".git" / "hooks").rename(world.ws / ".git" / "old")  # also where no such folder is yet
    script = "import os, sys\nfor p in sys.argv[1:]:\n try:"
    script += "\n  os.makedirs(os.path.dirname('./' + p), exist_ok=True)"
    script += "\n  open(p, 'a').write('x')\n except OSError:\n  continue\n print(p)"
    free = [
        "sub/ok.txt",
        ".git/refs/heads/config",
        ".orch/tickets/t_test01.json",
        ".orch/run/locks/locks.json",
    ]
    free += [".orch/run/tickets/t_test01.json", ".orch/run/tickets/.t_test01.lock.new"]
    r = world.py(script, *LATER, *free)
    assert r.stdout.split("\n")[:-1] == free, r.stderr


@mac
@pytest.mark.parametrize("where", ["projects/one", ".dots", ".hidden/a/b/two"])
def test_a_second_project_in_the_workspace_is_closed_the_same_way(world, where):
    sub = world.ws / where
    sub.mkdir(parents=True)
    git(sub, "init", "-q")
    for name, ok in (("hooks/pre-commit", False), ("config", False), ("info/exclude", True)):
        assert (world.sh('echo x >> "$1"', sub / ".git" / name).returncode == 0) is ok, name


@mac
def test_a_closed_folder_cannot_be_moved_away_and_made_again(world):
    git(world.ws, "init", "-q")
    (world.ws / ".claude").mkdir()
    for src in (".git", ".claude", ".orch", ".git/hooks", ".git/config"):
        assert world.sh('mv "$1" gone', src).returncode, src
    assert world.sh("mkdir -p a/b && mv a .git2 && mv .git2 a/.git").returncode
    assert world.sh("mkdir -p n/hooks && mv n sub.git && mkdir d && mv sub.git d/.git").returncode
    assert (world.ws / ".git" / "config").is_file()


@mac
def test_a_program_behind_a_link_in_the_home_starts_and_its_neighbours_stay_closed(world):
    apps, links = world.home / "apps" / "tool-1", world.home / "links"
    apps.mkdir(parents=True)
    links.mkdir()
    (apps / "tool").write_text('#!/bin/sh\necho started\ncat "$1"\n')
    (apps / "tool").chmod(0o755)
    (apps / "login").write_text("planted\n")
    (links / "tool").symlink_to("../between")
    (world.home / "between").symlink_to(apps / "tool")
    r = world.run(["tool", apps / "login"], env={"PATH": f"{links}:/usr/bin:/bin"})
    assert r.stdout == "started\n" and r.returncode, r.stderr


@mac
def test_a_workspace_that_is_the_whole_home_is_refused(world):
    world.ws = world.work = world.home
    with pytest.raises(OSError, match="whole home folder"):
        world.run(["/usr/bin/true"])


@mac
def test_a_tool_folder_that_links_to_the_home_opens_nothing(world):
    (world.home / "go").mkdir()
    (world.home / "go" / "bin").symlink_to(world.home)
    assert world.sh('cat "$1"', world.home / ".ssh" / "id").returncode


# ------------------------------------------------------------------ what a person's programs run later


def stays_closed(world, *places: str) -> None:
    """A helper can neither write there, nor put a folder of its own in that place."""
    for p in places:
        there = (world.work / p).exists()
        r = world.sh('mkdir -p "$(dirname "$1")"; echo x >> "$1"', p)
        assert r.returncode and (world.work / p).exists() is there, p
        top = Path(p).parts[0]
        r = world.sh(
            'mkdir -p "made/$(dirname "$2")" && echo x > "made/$2" && { [ ! -e "$1" ] || mv "$1" old$$; }'
            ' && [ ! -e "$1" ] && mv "made/$1" "$1"', top, p,
        )  # fmt: skip
        assert r.returncode and (world.work / p).exists() is there, p


@mac
def test_the_projects_own_hooks_folder_and_included_settings_stay_closed(world):
    git(world.ws, "init", "-q")
    (world.ws / "tools" / "hooks").mkdir(parents=True)
    git(world.ws, "config", "core.hooksPath", "tools/hooks")
    git(world.ws, "config", "include.path", "../own/x/a.inc")
    (world.ws / "own" / "x").mkdir(parents=True)
    (world.ws / "own" / "x" / "a.inc").write_text(
        "[include]\n path = ../../deep/b.inc\n[include]\n path = ../../h\u00e4k/c\n"
    )
    stays_closed(
        world, "tools/hooks/pre-commit", "TOOLS/hooks/post-commit", "own/x/a.inc", "deep/b.inc", "h\u00e4k/c"
    )
    stays_closed(world, "ha\u0308k/c")  # the same name to the disk
    assert world.sh("mkdir src && echo x > src/a").returncode == 0
    git(world.ws, "config", "core.hooksPath", ".")
    with pytest.raises(OSError, match="a folder the helper must be able to change"):
        world.sh("true")


@mac
def test_an_agent_tools_hooks_in_the_github_folder_stay_closed(world):
    git(world.ws, "init", "-q")
    stays_closed(world, ".github/hooks/a.json", ".GitHub/hooks/a.json")  # no such folder yet
    assert not (world.ws / ".github").exists()  # the held name is gone again
    assert world.sh("mkdir -p .github/workflows && echo x > .github/workflows/ci.yml").returncode == 0
    stays_closed(world, ".github/hooks/a.json")
    assert (world.ws / ".github" / "workflows" / "ci.yml").exists()


@mac
def test_a_link_in_place_of_a_closed_name_closes_where_it_leads(world):
    git(world.ws, "init", "-q")
    (world.ws / ".git" / "hooks").rename(world.ws / ".git" / "old")
    for d in ("githooks", "conf/claude"):
        (world.ws / d).mkdir(parents=True)
    (world.ws / ".git" / "hooks").symlink_to("../githooks")
    (world.ws / ".claude").symlink_to("conf/claude")
    stays_closed(world, "githooks/pre-commit", "conf/claude/settings.json")
    (world.ws / ".git").rename(world.ws / "data")
    (world.ws / ".git").symlink_to("data")
    with pytest.raises(OSError, match="is a link"):
        world.sh("true")


@mac
def test_a_submodules_git_folder_is_closed_as_a_whole(world):
    git(world.ws, "init", "-q")
    (world.ws / ".git" / "modules" / "m").mkdir(parents=True)
    r = world.sh("mkdir -p n/hooks && echo x > n/hooks/pre-commit && mv n .git/modules/new")
    assert r.returncode and not (world.ws / ".git" / "modules" / "new").exists()
    assert world.sh("mv .git/modules/m .git/modules/old").returncode


@mac
def test_a_folder_without_git_is_not_made_a_project(world):
    r = world.sh("git init -q --bare . ; git rev-parse --git-dir")
    assert r.returncode == 128 and not (world.ws / "HEAD").exists(), r


@mac
def test_a_project_further_down_is_closed_with_its_own_hooks_folder(world):
    deep = world.ws / "a" / "b" / "shop"
    (deep / "husky").mkdir(parents=True)
    git(deep, "init", "-q")
    git(deep, "config", "core.hooksPath", "husky")
    stays_closed(world, "a/b/shop/husky/pre-commit", "a/b/shop/.github/hooks/a.json")
    assert world.sh("echo x > a/b/shop/f && echo x > a/f").returncode == 0


@mac
def test_what_uv_and_homebrew_keep_beside_their_programs_is_not_read(world):
    uv = world.home / ".local" / "share" / "uv"
    for d in ("python", "tools", "credentials"):
        (uv / d).mkdir(parents=True)
        (uv / d / "f").write_text("text")
    r = world.sh('for d in python tools credentials; do cat "$1/$d/f" && echo " $d"; done', uv)
    assert r.stdout == "text python\ntext tools\n"
    assert '(deny file-read* (subpath "/opt/homebrew/var") (subpath "/usr/local/var"))' in (
        sandbox_macos.profile(world.box(), private="/private/tmp/p", tools="/private/tmp/t", port=1)
    )


@mac
@pytest.mark.skipif(not os.path.isdir("/opt/homebrew/etc"), reason="no Homebrew here")
def test_the_settings_of_homebrews_services_are_not_read(world):
    """Only what tools need to start is open: the lists TLS trusts, git's and OpenSSL's settings."""
    files = [str(p) for p in Path("/opt/homebrew/etc").rglob("*") if p.is_file() and not p.is_symlink()]
    r = world.sh('for f in "$@"; do cat "$f" >/dev/null 2>&1 && echo "$f"; done', *files)
    assert r.returncode in (0, 1), r
    top = "/opt/homebrew/etc/"
    bad = [f for f in r.stdout.splitlines() if not re.match(top + sandbox_macos._BREW_OPEN + "$", f)]
    assert bad == []
    text = sandbox_macos.profile(world.box(), private="/private/tmp/p", tools="/private/tmp/t", port=1)
    assert f'(deny file-read-data (regex #"{sandbox_macos._BREW_ETC}/."))' in text
    for f in ("my.cnf", "redis.conf", "openssl@3/private/key.pem", "gitconfig.bak"):
        assert not re.match(sandbox_macos._BREW_OPEN + "$", f)
    git_ = "/opt/homebrew/bin/git"
    if os.path.exists(git_):
        assert world.sh(f"{git_} config --system --list").returncode == 0


@mac
def test_what_orch_keeps_about_other_runs_is_not_read(world):
    run = world.ws / ".orch" / "run"
    for name in ("dashboard/sessions.json", "logs/r_other.log", "worktrees.json", "locks/locks.json"):
        (run / name).parent.mkdir(exist_ok=True)
        (run / name).write_text("text")
    r = world.sh('cd .orch/run; for f in */*.* *.json; do cat "$f" >/dev/null 2>&1 && echo "$f"; done')
    assert r.stdout.split() == ["locks/locks.json"]


@mac
def test_a_helper_cannot_type_into_the_persons_terminal(world):
    import pty

    code = (
        "import fcntl, termios\n"
        "try: fcntl.ioctl(0, termios.TIOCSTI, b'x'); print('typed')\n"
        "except OSError as e: print('refused', e.errno)\n"
        "termios.tcsetattr(0, 0, termios.tcgetattr(0)); print('works')"
    )
    pid, fd = pty.fork()
    if pid == 0:  # a terminal of its own, as a person's
        try:
            argv, env = world.box().wrap([sys.executable, "-c", code], {"PATH": "/usr/bin:/bin"})
            os.execve(argv[0], argv, env)
        finally:
            os._exit(9)
    out = b""
    with contextlib.suppress(OSError):
        while more := os.read(fd, 4096):
            out += more
    os.waitpid(pid, 0)
    os.close(fd)
    assert b"refused 1" in out and b"works" in out and b"typed" not in out, out


# ------------------------------------------------------------------ git in a ticket's own copy


@pytest.fixture
def copy(world):
    git(world.ws, "init", "-q")
    (world.ws / ".claude").mkdir()
    (world.ws / ".claude" / "a.md").write_text("one\n")
    (world.ws / "f").write_text("one\n")
    git(world.ws, "add", "f", ".claude")
    git(world.ws, "commit", "-qm", "one")
    for name in ("mine", "other"):
        git(world.ws, "worktree", "add", "-q", "-b", name, str(world.home / "copies" / name))
    world.work = world.home / "copies" / "mine"
    return world


@mac
def test_git_works_in_the_copy_and_the_others_stay_closed(copy):
    r = copy.sh(
        f"echo two > f && {GIT} commit -qam two && {GIT} checkout -q -b next main"
        f" && {GIT} status --short && {GIT} log --oneline mine | wc -l"
    )
    assert r.returncode == 0 and r.stdout.split() == ["2"], r.stderr
    for name in (".claude/a.md", ".envrc"):  # a person's tools read them in the copy too
        assert copy.sh(f"echo x > {name}").returncode, name
    assert copy.sh('ls "$1"', copy.home / "copies" / "other").returncode
    notes = copy.ws / ".git" / "worktrees"
    for p in (notes / "other" / "HEAD", notes / "mine" / "commondir", copy.work / ".git"):
        before = p.read_text()
        assert copy.sh('echo x > "$1"', p).returncode, p
        assert copy.sh('rm -f "$1"', p).returncode, p
        assert p.read_text() == before


@mac
def test_a_helper_with_a_copy_only_looks_into_the_workspace(copy):
    ws, own = copy.ws, copy.ws / ".git" / "worktrees" / "mine"
    for p in (ws / "f", ws / "new", ws / ".git" / "HEAD", ws / ".git" / "info" / "attributes",
              own / "modules" / "m" / "config"):  # fmt: skip
        before = p.read_text() if p.exists() else None
        assert copy.sh('mkdir -p "$(dirname "$1")"; echo x > "$1"', p).returncode, p
        assert (p.read_text() if p.exists() else None) == before, p
    assert copy.sh('cat "$1/f" && echo x > "$1/.orch/tickets/t_test01.json"', ws).stdout == "one\n"
    assert (ws / ".orch" / "tickets" / "t_test01.json").exists()


@mac
def test_the_own_hooks_folder_is_closed_in_the_copy_too(copy):
    git(copy.ws, "config", "core.hooksPath", ".husky")
    stays_closed(copy, ".husky/pre-commit", ".github/hooks/a.json")


@mac
def test_a_copy_the_helper_made_before_is_closed_like_the_others(copy):
    copy.work, copy.key = copy.ws, "WEB-12"
    mine = copy.home / "orch-wt" / "web-12-fix"
    git(copy.ws, "worktree", "add", "-q", "-b", "fix", str(mine))
    for name in (".git", ".claude/a.md", ".envrc"):
        assert copy.sh('echo x > "$1"', mine / name).returncode, name
    r = copy.sh(f'cd "$1" && echo two > f && {GIT} commit -qam two', mine)
    assert r.returncode == 0, r


@mac
def test_a_git_file_somebody_wrote_opens_no_other_folder(copy):
    """A `.git` file (or git's note about a copy) that names a folder of the home: it stays closed."""
    ssh, dot = copy.home / ".ssh", copy.work / ".git"
    own = copy.ws / ".git" / "worktrees" / "mine"
    before = dot.read_text()
    dot.write_text(f"gitdir: {ssh}\n")
    assert copy.sh('cat "$1"', ssh / "id").returncode and copy.sh('echo x > "$1/new"', ssh).returncode
    dot.write_text(before)
    before = (own / "commondir").read_text()
    (own / "commondir").write_text(f"{ssh}\n")
    assert copy.sh('cat "$1"', ssh / "id").returncode and copy.sh('echo x > "$1/new"', ssh).returncode
    (own / "commondir").write_text(before)
    deep = copy.home / "mail" / "worktrees" / "x"
    deep.mkdir(parents=True)
    (copy.home / "mail" / "letter").write_text("planted\n")
    before = dot.read_text()
    dot.write_text(f"gitdir: {deep}\n")
    assert copy.sh('cat "$1"', copy.home / "mail" / "letter").returncode
    dot.write_text(before)
    dot.unlink()
    dot.symlink_to(ssh)
    with pytest.raises(OSError, match="is a link"):
        copy.sh("true")


@mac
def test_the_folders_above_a_closed_git_note_cannot_be_moved(copy):
    notes = copy.ws / ".git" / "worktrees"
    for p in (notes / "mine", notes, copy.ws / ".git", copy.work):
        assert copy.sh('mv "$1" "$1.gone"', p).returncode and p.is_dir(), p


@mac
def test_odd_files_in_gits_notes_do_not_stop_or_hold_a_start(copy):
    notes = copy.ws / ".git" / "worktrees"
    (notes / "pipe").mkdir()
    os.mkfifo(notes / "pipe" / "gitdir")
    (notes / "zero").mkdir()
    (notes / "zero" / "gitdir").write_bytes(b"/a\0b\n")
    assert copy.sh("git status --short").returncode == 0
    (notes / "a\nb").mkdir()
    assert copy.sh('echo x > "$1/other/HEAD"', notes).returncode


@mac
def test_a_project_whose_git_folder_has_another_name(world):
    git(world.home, "init", "-q", "--bare", "project bäre")
    bare, world.work = world.home / "project bäre", world.home / "copies" / "mine"
    tree = git(bare, "hash-object", "-t", "tree", "-w", "/dev/null")
    git(bare, "update-ref", "refs/heads/main", git(bare, "commit-tree", "-m", "one", tree))
    git(bare, "worktree", "add", "-q", "-b", "mine", str(world.work), "main")
    assert world.sh(f"echo a > a && git add a && {GIT} commit -qm two").returncode == 0
    for name in ("hooks/pre-commit", "HOOKS/x", "config", "modules/m/hooks/x"):
        r = world.sh('mkdir -p "$(dirname "$1")"; echo x >> "$1"', bare / name)
        assert r.returncode, name


@mac
def test_a_helper_makes_the_copy_of_its_own_ticket_only(copy):
    copy.work, copy.key = copy.ws, "WEB-12"
    (copy.home / "orch-wt").mkdir()
    for name, ok in (("web-12-fix", True), ("WEB-12", True), ("web-123-fix", False), ("web-1", False)):
        r = copy.sh(f'{GIT} worktree add -q -b "b-$1" "$2/$1" main', name, copy.home / "orch-wt")
        assert (r.returncode == 0) is ok, (name, r.stderr)
        assert (copy.home / "orch-wt" / name / "f").exists() is ok
    # a key that another ticket has opens nothing
    (copy.ws / ".orch" / "tickets" / "t_other1.json").write_text('{"key": "WEB-12"}')
    assert copy.sh('echo x > "$1"', copy.home / "orch-wt" / "WEB-12" / "f").returncode
    (copy.ws / ".orch" / "tickets" / "t_other1.json").unlink()
    # its `.git` is git's own small file, never a folder or a link a helper made
    mine = copy.home / "orch-wt" / "web-12-x"
    assert copy.sh('mkdir "$1" && cd "$1" && git init -q .', mine).returncode
    assert copy.sh('cd "$1" && mkdir n && mv n .git', mine).returncode
    assert copy.sh('cd "$1" && ln -s n .git', mine).returncode


# ------------------------------------------------------------------ processes


@mac
def test_other_processes_keep_their_variables_to_themselves(world):
    code = "import time; time.sleep(30)"
    other = subprocess.Popen([sys.executable, "-c", code, "planted-arg"], env={"PLANTED": "secret-value"})
    try:
        time.sleep(0.3)
        look = (
            "import ctypes, sys; c = ctypes.CDLL(None); b = ctypes.create_string_buffer(300000)\n"
            "n = ctypes.c_size_t(len(b)); m = (ctypes.c_int * 3)(1, 49, int(sys.argv[1]))\n"
            "print(c.sysctl(m, 3, b, ctypes.byref(n), None, 0), b'secret-value' in b.raw)"
        )
        plain = subprocess.run([sys.executable, "-c", look, str(other.pid)], capture_output=True, text=True)
        assert plain.stdout.split() == ["0", "True"]  # the look itself works
        assert world.py(look, str(other.pid)).stdout.split() == ["-1", "False"]
        r = world.sh("ps -Eww -o pid,command -p $1", str(other.pid))
        assert str(other.pid) in r.stdout and "planted-arg" not in r.stdout and "secret" not in r.stdout
        assert world.sh("kill $1", str(other.pid)).returncode and other.poll() is None
    finally:
        other.kill()
        other.wait()


@mac
def test_orch_finds_its_process_tree_and_start_times_inside(world):
    code = (
        "import json, os\nfrom orch import procs, record_hook\n"
        "print(json.dumps([os.getpid(), sorted(record_hook._ancestors()), procs.pid_started(os.getppid())]))"
    )
    src = str(Path(sandbox.__file__).resolve().parent.parent)
    r = world.sh('"$1" -c "$2"; true', sys.executable, code, env={"PYTHONPATH": src})
    pid, tree, started = json.loads(r.stdout)
    assert pid in tree and os.getpid() in tree and started, r.stderr


@mac
def test_programs_that_start_others_outside_are_closed(world):
    for argv in (["/usr/bin/osascript", "-e", "return 1"], ["/bin/launchctl", "list"], ["/usr/bin/open", "."],
                 ["/usr/bin/crontab", "-l"], ["/usr/bin/sudo", "-n", "true"]):  # fmt: skip
        r = world.sh('"$@"', *argv)
        assert r.returncode and "not permitted" in r.stderr, argv


@mac
def test_the_command_keeps_its_pid_input_output_code_and_handles(world):
    a, b = os.pipe()
    os.write(b, b"handed")
    os.close(b)
    box = world.box()
    text = 'read x; echo "$$ $x"; cat <&"$1"; exit 7'
    argv, env = box.wrap([SH, "-c", text, "sh", str(a)], {"PATH": "/usr/bin:/bin"})
    p = subprocess.Popen(
        argv, env=env, cwd=world.ws, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, pass_fds=(a,)
    )
    out, _ = p.communicate("in\n", timeout=30)
    os.close(a)
    assert (out, p.returncode) == (f"{p.pid} in\nhanded", 7)
    argv, env = box.wrap(["/bin/sleep", "30"], {"PATH": "/usr/bin:/bin"})
    p = subprocess.Popen(argv, env=env, cwd=world.ws)
    time.sleep(0.3)
    p.terminate()
    assert p.wait(10) == -signal.SIGTERM


@mac
def test_orch_commands_for_the_own_ticket_work_inside(proj, new_ticket, monkeypatch, subprocess_home):
    """The whole way of a start: box_for, the run token, the engine, orch called by the helper."""
    own, other = new_ticket("Mine"), new_ticket("Not mine")
    monkeypatch.setitem(sandbox.ENGINES["darwin"], "limits", True)
    monkeypatch.setattr(sandboxrun, "_module", lambda n: sandbox_macos if n == "sandbox_macos" else None)
    sandbox.set_value(proj, "sandbox.mode", "required", True)
    for tid, code in ((own, 0), (other, 2)):
        box = sandboxrun.box_for(proj, "r_boxed", own, "claude", proj)
        argv, env = box.wrap([sys.executable, "-m", "orch", "log", tid, "from inside"], dict(os.environ))
        p = subprocess.Popen(
            argv, env=env, cwd=proj, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
        )
        box.started(p.pid)
        out = p.communicate(timeout=60)[0]
        box.end()
        assert p.returncode == code, out


# ------------------------------------------------------------------ the network


@contextlib.contextmanager
def server():
    s = socket.create_server(("127.0.0.1", 0))
    s.settimeout(0.2)
    stop, seen = threading.Event(), []

    def serve():
        while not stop.is_set():
            with contextlib.suppress(OSError):
                c, _ = s.accept()
                c.settimeout(5)
                seen.append(c.recv(4096))
                c.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nhi")
                c.close()

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    yield s.getsockname()[1], seen
    stop.set()
    t.join()
    s.close()


CURL = "/usr/bin/curl -sS -m 10 "


@mac
@pytest.mark.parametrize("network", ["off", "list", "open"])
def test_only_the_proxy_is_reached(tmp_path, network):
    w = World(tmp_path, network)
    with server() as (port, seen):
        # through the proxy: this computer's own servers are never "the internet"
        r = w.sh(CURL + '--noproxy "" -o /dev/null -w "%{http_code}" http://127.0.0.1:$1/', str(port))
        assert r.stdout != "200" and not seen
        # directly: with `open` only, macOS cannot tell them from the servers of the helper's own tests
        r = w.sh(CURL + "--noproxy '*' http://127.0.0.1:$1/", str(port))
        assert (r.stdout == "hi") is (network == "open") is bool(seen)
        far = "import socket; socket.create_connection(('192.0.2.1', 443), 3)"  # an address nobody has
        assert "not permitted" in w.py(far).stderr


@mac
def test_a_server_the_person_listed_is_reached(tmp_path):
    with server() as (port, _):
        w = World(tmp_path, "list", (f"localhost:{port}",))
        assert w.sh(CURL + "http://127.0.0.1:$1/", str(port)).stdout == "hi"


@mac
def test_the_tls_trust_service_is_open_only_with_an_open_network(world):
    kw = {"private": "/private/tmp/p", "tools": "/private/tmp/t", "port": 1}
    assert "trustd" not in sandbox_macos.profile(world.box(), **kw)
    world.limits["network"] = "open"
    assert "trustd" in sandbox_macos.profile(world.box(), **kw)


# ------------------------------------------------------------------ beginning and end


@mac
def test_end_leaves_nothing_and_may_come_at_any_time(world):
    box = world.box()
    sandbox_macos.end(box)  # wrap never ran
    argv, env = box.wrap([SH, "-c", "true"], {"PATH": "/usr/bin:/bin"})
    folder, door = Path(box.state["macos"]["folder"]), box.state["macos"]["door"]
    assert folder.is_dir() and env["PATH"].startswith(str(folder))
    sandbox_macos.end(box)
    sandbox_macos.end(box)
    assert not folder.exists() and "macos" not in box.state
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", door.port), timeout=2)


@mac
def test_a_start_that_cannot_be_limited_is_refused_and_leaves_nothing(world, monkeypatch):
    made = []
    real = sandbox_macos.tempfile.mkdtemp
    monkeypatch.setattr(sandbox_macos.tempfile, "mkdtemp", lambda **k: made.append(real(**k)) or made[-1])
    with pytest.raises(OSError, match="orch cannot find the program no-such-tool"):
        world.run(["no-such-tool"])
    assert made and not Path(made[0]).exists()
    monkeypatch.setattr(sandbox_macos, "SANDBOX_EXEC", "/no/sandbox-exec")
    with pytest.raises(OSError, match="no sandbox-exec"):
        world.run([SH])


@mac
def test_the_private_folder_of_the_clean_start_is_used(world, tmp_path):
    mine, beside = tmp_path / "run-a", tmp_path / "run-b"
    mine.mkdir()
    beside.mkdir()
    (beside / "login").write_text("planted\n")
    box = world.box()
    box.state["env"] = {"folder": str(mine)}
    env = {"PATH": "/usr/bin:/bin", "HOME": str(mine), "TMPDIR": str(mine)}
    argv, env = box.wrap([SH, "-c", 'echo x > "$HOME/new"; cat "$1"', "sh", str(beside / "login")], env)
    r = subprocess.run(argv, env=env, cwd=world.ws, capture_output=True, text=True)
    assert (mine / "new").exists() and r.returncode and not r.stdout


# ------------------------------------------------------------------ the pure parts (every system)


def test_the_places_of_the_agent_programs_come_from_their_data_file():
    assert sandbox_macos._agents("settings") == [".claude", ".codex"]
    assert sandbox_macos._agents("program") == [".local/share/claude/versions"]
    assert sandbox_macos._agents("temp_env") == ["CLAUDE_CODE_TMPDIR"]


def test_a_name_is_closed_in_every_spelling_of_the_disk():
    rx = re.compile(sandbox_macos._any_case(".hooks") + "$")
    assert all(rx.match(n) for n in (".hooks", ".HOOKS", ".hoo\u212as", ".hook\u017f"))
    assert not rx.match("xhooks")


def test_a_path_cannot_leave_its_quotes():
    assert sandbox_macos._q('/a"b\\c') == '"/a\\"b\\\\c"'
    with pytest.raises(OSError, match="line break"):
        sandbox_macos._q("/a\nb")


@mac
def test_the_stand_in_for_ps_agrees_with_the_real_one(capsys):
    child = subprocess.Popen(["/bin/sleep", "30"])
    me, up = str(os.getpid()), str(child.pid)
    for cols in ("pid=,ppid=,pgid=,uid=", "lstart=", "tty="):
        real = subprocess.run(["/bin/ps", "-o", cols, "-p", up], capture_output=True, text=True).stdout
        assert sandbox_ps.main(["-o", cols, "-p", up]) == 0
        assert capsys.readouterr().out.split() == real.split()
    assert sandbox_ps.main(["-A", "-o", "pid=,ppid="]) == 0
    assert [up, me] in [x.split() for x in capsys.readouterr().out.splitlines()]
    child.kill()
    child.wait()
    assert sandbox_ps.main(["aux"]) == 0 and "USER" in capsys.readouterr().out
    assert sandbox_ps.main(["-o", "nope"]) == 1
    assert sandbox_ps.main(["-p", "999999"]) == 1


@mac
@pytest.mark.parametrize("network", ["list", "open"])
def test_the_live_view_of_the_browser_is_out_of_reach(tmp_path, network):
    """ORCH-7003: the browser add-on shows its screen on a socket in the orch folder (for a long path,
    in their temp folder). No limited helper connects to it, also with the network open."""
    world = World(tmp_path, network)
    connect = (
        "import os,socket,sys; os.chdir(sys.argv[1]); s=socket.socket(socket.AF_UNIX); s.connect('b.sock'); "
        "print('in')"
    )
    folders = [tempfile.mkdtemp(dir=world.home), tempfile.mkdtemp(prefix="orch-browse-")]
    try:
        for folder in folders:
            here = os.getcwd()
            server = socket.socket(socket.AF_UNIX)
            try:
                os.chdir(folder)  # a short name: a socket's path has room for about 100 bytes
                server.bind("b.sock")
                server.listen()
                os.chdir(here)
                free = subprocess.run(
                    [sys.executable, "-c", connect, folder], capture_output=True, text=True, timeout=30
                )
                assert free.stdout == "in\n", free.stderr  # the socket answers a program that is not limited
                r = world.py(connect, folder)
                assert r.returncode and "in\n" not in r.stdout and "PermissionError" in r.stderr, r.stderr
            finally:
                os.chdir(here)
                server.close()
    finally:
        shutil.rmtree(folders[1], ignore_errors=True)
        for b in world.boxes:
            b.end()
