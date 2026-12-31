"""Add-ons from a git link (ORCH-4320): link parsing, the checks before anything is written or run, the add
card, its own environment, update with new permissions marked, go back, remove; broken and unsafe refused.

A fresh outside repo is made from marketplace/template in every test (a local bare repo, `file://`), so the
whole flow runs with the real git and uv, without the network."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from orch import addongit, addons, addonsnap, cli
from orch.errors import Refused

TEMPLATE = Path(__file__).resolve().parents[2] / "marketplace" / "template"
MANIFEST = "addons/printer/src/orch_printer/orch-addon.toml"

needs_tools = pytest.mark.skipif(
    shutil.which("git") is None or shutil.which("uv") is None, reason="needs git and uv"
)


def _git(cwd: Path, *args: str) -> str:
    env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1"}
    r = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.autocrlf=false", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return r.stdout.strip()


class Repo:
    """A source repo made from the template, and the bare repo the link points at."""

    def __init__(self, base: Path):
        self.src = base / "src"
        shutil.copytree(TEMPLATE, self.src)
        self.bare = base / "repo.git"
        _git(self.src, "init", "-q", "-b", "main")
        self.commit("template")
        _git(base, "clone", "-q", "--bare", str(self.src), str(self.bare))
        self.link = self.bare.resolve().as_uri()

    def edit(self, rel: str, old: str, new: str) -> None:
        p = self.src / rel
        text = p.read_text(encoding="utf-8")
        assert old in text, (rel, old)
        p.write_text(text.replace(old, new), encoding="utf-8")

    def commit(self, msg: str) -> None:
        _git(self.src, "add", "-A")
        _git(self.src, "commit", "-qm", msg)

    def push(self, msg: str) -> None:
        self.commit(msg)
        _git(self.src, "push", "-q", str(self.bare), "main")


@pytest.fixture
def repo(tmp_path):
    return Repo(tmp_path / "outside")


@pytest.fixture
def run(capfd):
    def _run(*argv):
        code = cli.main(list(argv))
        cap = capfd.readouterr()
        return code, cap.out, cap.err

    return _run


@pytest.fixture
def ws(proj, run, monkeypatch):
    code, _, err = run("init", "--yes")
    assert code == 0, err
    # the test home is no ~/.orch-test folder of a real account: let the snapshot rule count it as one
    orig = addonsnap._bases
    monkeypatch.setattr(addonsnap, "_bases", lambda: [*orig(), addons.guarded_home_of(proj)])
    return proj


# ---------------------------------------------------------------- the link


@pytest.mark.parametrize(
    ("text", "link", "name", "ref", "label"),
    [
        ("https://github.com/acme/orch-addons", "https://github.com/acme/orch-addons", None, None,
         "github.com/acme/orch-addons"),
        ("https://github.com/acme/orch-addons.git#printer@v1.2", "https://github.com/acme/orch-addons.git",
         "printer", "v1.2", "github.com/acme/orch-addons"),
        ("git@git.corp.example:tools/addons.git@main", "git@git.corp.example:tools/addons.git", None, "main",
         "git.corp.example/tools/addons"),
        ("ssh://git@host:2222/a/b#printer", "ssh://git@host:2222/a/b", "printer", None, "host/a/b"),
        ("file:///srv/git/addons.git", "file:///srv/git/addons.git", None, None, "/srv/git/addons.git"),
    ],
)  # fmt: skip
def test_parse_link(text, link, name, ref, label):
    got = addongit.parse(text)
    assert got == {"link": link, "name": name, "ref": ref, "label": label}
    assert addongit.is_link(text)


@pytest.mark.parametrize(
    "text",
    ["", "-oProxyCommand=x", "https://ghp_token@github.com/a/b", "https://user:pw@host/a",
     "http://github.com/a/b", "git://host/a", "https://host", "file://relative/x",
     "https://h/a b", "https://h/a#Bad_Name", "https://h/a#ticket", "https://h/a@-x", "ext::sh -c x"],
)  # fmt: skip
def test_parse_refuses(text):
    with pytest.raises(Refused):
        addongit.parse(text)


def test_names_and_folders_are_no_links():
    for text in ("printer", "./printer", "/abs/printer", "~/printer", "dir/printer"):
        assert not addongit.is_link(text)


# ---------------------------------------------------------------- the file list, before any file is written


def _tree(*rows: tuple[str, str, int]) -> bytes:
    return b"".join(f"{mode} blob {'a' * 40} {size}\t{path}".encode() + b"\0" for mode, path, size in rows)


@pytest.mark.parametrize(
    ("rows", "words"),
    [
        ([("120000", "addons/printer/link", 5)], "is a link"),
        ([("160000", "vendor/lib", 0)], "submodule"),
        ([("100644", "a/../b", 1)], "not safe"),
        ([("100644", "docs/CON.txt", 1)], "not safe"),
        ([("100644", "docs/x:stream", 1)], "not safe"),
        ([("100644", "docs/trailing.", 1)], "not safe"),
        ([("100644", ".GIT/config", 1)], "not safe"),
        ([("100644", "README.md", 1), ("100644", "readme.md", 1)], "twice"),
        ([("100644", "big.bin", 6 * 1024 * 1024)], "too big"),
    ],
)
def test_check_tree_refuses(rows, words):
    with pytest.raises(Refused, match=words):
        addongit.check_tree(_tree(*rows))


def test_check_tree_takes_plain_files():
    addongit.check_tree(_tree(("100644", "a/b.py", 10), ("100755", "run.sh", 10)))


# ---------------------------------------------------------------- the lock file


def _lock_folder(tmp_path: Path, lock: str, name: str = "orch-printer") -> Path:
    (tmp_path / "pyproject.toml").write_text(f'[project]\nname = "{name}"\n', encoding="utf-8")
    (tmp_path / "uv.lock").write_text(lock, encoding="utf-8")
    return tmp_path


H = "sha256:" + "a" * 64
REG = 'source = { registry = "https://pypi.org/simple" }\n'
OWN = '[[package]]\nname = "orch-printer"\nversion = "0.1.0"\nsource = { editable = "." }\n'


def _pkg(name: str, version: str, more: str = "") -> str:
    return (
        f'[[package]]\nname = "{name}"\nversion = "{version}"\n'
        + REG
        + more
        + f'wheels = [{{ url = "https://x/{name}.whl", hash = "{H}" }}]\n'
    )


def test_lock_takes_pypi_wheels_and_leaves_dev_tools_out(tmp_path):
    lock = (
        "version = 1\n" + OWN + 'dependencies = [{ name = "requests" }, { name = "colorama", marker = '
        "\"sys_platform == 'win32'\" }]\n"
        '[package.dev-dependencies]\ndev = [{ name = "pytest" }]\n'
        + _pkg("requests", "2.32.3", 'dependencies = [{ name = "idna" }]\n')
        + _pkg("idna", "3.7")
        + _pkg("colorama", "0.4.6")
        + _pkg("pytest", "8.0.0")
    )
    got = addongit.read_lock(_lock_folder(tmp_path, lock))
    assert [(p["name"], p["version"], p["marker"]) for p in got] == [
        ("colorama", "0.4.6", "(sys_platform == 'win32')"),
        ("idna", "3.7", None),
        ("requests", "2.32.3", None),
    ]
    req = addongit.requirements(got)
    assert "requests==2.32.3 --hash=" + H in req and "pytest" not in req
    assert "colorama==0.4.6 ; (sys_platform == 'win32') --hash=" in req


@pytest.mark.parametrize(
    ("extra", "words"),
    [
        ('[[package]]\nname = "evil"\nversion = "1"\nsource = { registry = "https://evil.example/simple" }\n'
         f'wheels = [{{ url = "u", hash = "{H}" }}]\n', "does not come from PyPI"),
        ('[[package]]\nname = "evil"\nversion = "1"\nsource = { git = "https://x/y" }\n',
         "does not come from PyPI"),
        ('[[package]]\nname = "evil"\nversion = "1"\nsource = { registry = "https://pypi.org/simple" }\n'
         'sdist = { url = "u", hash = "sha256:' + "b" * 64 + '" }\n', "no hashed wheel"),
    ],
)  # fmt: skip
def test_lock_refuses(tmp_path, extra, words):
    with pytest.raises(Refused, match=words):
        addongit.read_lock(_lock_folder(tmp_path, "version = 1\n" + OWN + extra))


def test_a_condition_of_a_dependency_keeps_its_parents(tmp_path):
    """b is needed only where a is (Windows) and only with a's extra: b's condition says both."""
    lock = (
        "version = 1\n"
        + OWN
        + 'dependencies = [{ name = "a", marker = "sys_platform == \'win32\'" }]\n'
        + _pkg("a", "1.0", 'dependencies = [{ name = "b", marker = "python_version >= \'3.12\'" }]\n')
        + _pkg("b", "2.0")
    )
    got = {p["name"]: p["marker"] for p in addongit.read_lock(_lock_folder(tmp_path, lock))}
    assert got["b"] == "((sys_platform == 'win32') and (python_version >= '3.12'))"


@pytest.mark.parametrize(
    "marker", ["x\\r--index-url https://evil/simple", "os_name == 'nt' #", "a\\u2028b", "a; b"]
)
def test_a_condition_with_odd_characters_is_refused(tmp_path, marker):
    """Nothing in a condition may start a new line, an option or a comment of the requirements file."""
    dep = f'dependencies = [{{ name = "a", marker = "{marker}" }}]\n'
    lock = "version = 1\n" + OWN + dep + _pkg("a", "1.0")
    with pytest.raises(Refused, match="unreadable condition"):
        addongit.read_lock(_lock_folder(tmp_path, lock))


def test_no_lock_is_refused(tmp_path):
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\n', encoding="utf-8")
    with pytest.raises(Refused, match="no uv.lock"):
        addongit.read_lock(tmp_path)


def test_template_lock_is_ready():
    assert addongit.read_lock(TEMPLATE / "addons" / "printer") == []


# ---------------------------------------------------------------- the cleaned environment


def test_clean_env_keeps_no_keys():
    env = {
        "PATH": "/bin", "HOME": "/h", "ANTHROPIC_API_KEY": "k", "GH_TOKEN": "t", "SSH_AUTH_SOCK": "/s",
        "ORCH_DASH_TOKEN": "x", "PYTHONPATH": "/evil", "VIRTUAL_ENV": "/v", "ORCH_ADDON": "printer",
        "ORCH_ROOT": "/w", "ORCH_BIN": "/o", "LC_ALL": "C", "Path": "/win",
        "HTTPS_PROXY": "http://proxy.corp:3128", "http_proxy": "http://me:secret@proxy.corp:3128",
    }  # fmt: skip
    got = addongit.clean_env(env)
    assert set(got) == {
        "PATH", "HOME", "ORCH_ADDON", "ORCH_ROOT", "ORCH_BIN", "LC_ALL", "Path", "PYTHONIOENCODING",
        "HTTPS_PROXY",
        "PYTHONDONTWRITEBYTECODE", "PYTHONNOUSERSITE",
    }  # fmt: skip


# ---------------------------------------------------------------- the whole journey, by command


@needs_tools
def test_add_update_back_remove(ws, repo, run):
    code, out, err = run("addon", "add", repo.link, "--preview", "--json")
    assert code == 0, err
    card = json.loads(out)
    assert card["name"] == "printer" and card["from"] == str(repo.bare.resolve()).replace("\\", "/")
    assert card["checked_by_orch"] is False and card["permissions"]["programs"] == ["lpstat"]
    assert card["packages"] == [] and "printer" in card["helper_text"]
    assert not addons.installed_here("printer")  # preview adds nothing

    code, out, err = run("addon", "add", repo.link)  # no --yes, no terminal: the card and the way to say yes
    assert code == 2 and "--yes" in err + out and "not checked by orch" in err + out
    assert not addons.installed_here("printer")

    code, out, err = run("addon", "add", repo.link, "--yes", "--json")  # the page reads one JSON answer
    assert code == 0, err
    assert json.loads(out)["ok"] is True and "not checked by orch" in err
    e = next(e for e in addons.registry() if e["name"] == "printer")
    assert e["git"]["commit"] == card["commit"] and e["hash"] == card["hash"]
    env = Path(e["env"])
    assert env.parent == addons.home() / "addon-envs" / "printer"
    assert addons.discover()["printer"]["python"] == str(addongit.env_python(env))
    listed = json.loads((ws / ".orch/addons.json").read_text(encoding="utf-8"))["active"]["printer"]
    assert listed["source"]["git"] == repo.link and listed["source"]["commit"] == card["commit"]

    code, out, err = run("printer", "status", "--json")  # runs from its own environment
    assert code == 0, err
    assert "printers" in json.loads(out)

    code, out, _ = run("addon", "list", "--json")
    row = next(r for r in json.loads(out) if r["name"] == "printer")
    assert row["source"] == "git" and row["commit"] == card["short"] and row["active"]
    # the dashboard counts only source "built-in" as shipped: this add-on's page runs sandboxed in an opaque
    # origin with no frame pass, so it can never use the person's session (c4)

    # the author adds a permission and a new version
    repo.edit(MANIFEST, 'programs = ["lpstat"]', 'programs = ["lpstat"]\nnetwork = ["printer.local"]')
    repo.edit(MANIFEST, 'version = "0.1.0"', 'version = "0.2.0"')
    repo.push("talks to the printer")
    code, out, err = run("addon", "outdated", "--json")
    assert code == 0, err
    assert [r["name"] for r in json.loads(out) if "new_commit" in r] == ["printer"]

    code, out, err = run("addon", "update", "printer", "--preview", "--json")
    assert code == 0, err
    up = json.loads(out)
    assert up["changes"]["new_permissions"] == {"network": ["printer.local"]}
    assert "NEW permission: Talks to printer.local" in up["changes"]["lines"]
    code, out, _ = run("addon", "update", "printer", "--preview")
    assert "printer.local (NEW)" in out

    code, out, err = run("addon", "update", "printer", "--yes", "--json")
    assert code == 0, err
    assert json.loads(out)["changes"]["new_permissions"] == {"network": ["printer.local"]}
    e2 = next(e for e in addons.registry() if e["name"] == "printer")
    assert e2["version"] == "0.2.0" and e2["previous"]["hash"] == e["hash"]
    assert Path(e["env"]).is_dir() and Path(e2["env"]).is_dir()  # the old one stays for Go back
    assert run("printer", "status", "--json")[0] == 0

    code, out, err = run("addon", "back", "printer", "--yes", "--json")
    assert code == 0, err
    assert json.loads(out)["version"] == "0.1.0"
    e3 = next(e for e in addons.registry() if e["name"] == "printer")
    assert e3["hash"] == e["hash"] and e3["previous"]["hash"] == e2["hash"]
    assert "printer" in addons.active(ws)

    code, out, err = run("addon", "remove", "printer")
    assert code == 0, err
    assert run("printer", "status")[0] == 2
    code, out, err = run("addon", "uninstall", "printer")
    assert code == 0, err
    assert not addons.installed_here("printer")
    assert not (addons.home() / "addon-envs" / "printer").exists()


# A background process of its own: start leaves a running one alone, as every add-on's does.
SERVICE = """import json
import os
import subprocess
import sys
from pathlib import Path

CODE = "one"


def main():
    f = Path(os.environ["ORCH_ROOT"]) / ".orch/run/printer.json"
    now = json.loads(f.read_text()) if f.exists() else None
    if sys.argv[1] == "start" and now is None:
        f.parent.mkdir(parents=True, exist_ok=True)
        no = subprocess.DEVNULL
        p = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(120)"], stdin=no, stdout=no, stderr=no
        )
        now = {"pid": p.pid, "code": CODE}
        f.write_text(json.dumps(now))
    if sys.argv[1] == "stop":
        if now is not None:
            os.kill(now["pid"], 15)
            f.unlink()
        print(json.dumps({"stopped": now is not None}))
        return 0
    print(json.dumps({"running": now is not None, **(now or {})}))
    return 0
"""


@needs_tools
def test_update_and_back_restart_a_running_background_part(ws, repo, run):
    """After an update the new version's code runs, after Go back the earlier one's; never the old process."""
    cli_py = "addons/printer/src/orch_printer/cli.py"
    (repo.src / cli_py).write_text(SERVICE, encoding="utf-8")
    repo.edit(MANIFEST, 'run = "orch_printer"', 'run = "orch_printer"\nbackground = true')
    repo.push("a background part")
    record = ws / ".orch/run/printer.json"

    def runs():
        return json.loads(record.read_text(encoding="utf-8"))

    try:
        code, out, err = run("addon", "add", repo.link, "--yes")
        assert code == 0 and "Started: printer" in out, err
        first = runs()
        assert first["code"] == "one"

        repo.edit(cli_py, 'CODE = "one"', 'CODE = "two"')
        repo.push("version two")
        code, out, err = run("addon", "update", "printer", "--yes")
        assert code == 0 and "Restarted: printer" in out, out + err
        second = runs()
        assert second["code"] == "two" and second["pid"] != first["pid"]

        code, out, err = run("addon", "back", "printer", "--yes")
        assert code == 0 and "Restarted: printer" in out, out + err
        assert runs()["code"] == "one"
    finally:
        run("addon", "remove", "printer")
    assert not record.exists()


@needs_tools
def test_changed_copy_turns_it_off(ws, repo, run):
    assert run("addon", "add", repo.link, "--yes")[0] == 0
    e = next(e for e in addons.registry() if e["name"] == "printer")
    cli_py = Path(e["source"]) / "src" / "orch_printer" / "cli.py"
    cli_py.write_text(cli_py.read_text(encoding="utf-8") + "\n# changed\n", encoding="utf-8")
    assert "printer" not in addons.active(ws)
    code, out, err = run("printer", "status")
    assert code == 2


@needs_tools
def test_a_pinned_commit_still_follows_the_branch(ws, repo, run):
    """The page adds exactly the commit its card showed (--commit); updates still follow the link's branch."""
    card = json.loads(run("addon", "add", repo.link, "--preview", "--json")[1])
    pin = ("--commit", card["commit"], "--expect", card["hash"])
    code, out, err = run("addon", "add", repo.link, *pin, "--yes")
    assert code == 0, err
    e = next(e for e in addons.registry() if e["name"] == "printer")
    assert e["git"]["commit"] == card["commit"] and e["git"]["ref"] is None
    repo.edit(MANIFEST, 'version = "0.1.0"', 'version = "0.2.0"')
    repo.push("newer")
    up = json.loads(run("addon", "update", "printer", "--preview", "--json")[1])
    assert up["version"] == "0.2.0" and up["commit"] != card["commit"]


@needs_tools
def test_expect_refuses_other_content(ws, repo, run):
    code, out, err = run("addon", "add", repo.link, "--yes", "--expect", "0" * 64)
    assert code == 2 and "changed since you read its card" in err + out
    assert not addons.installed_here("printer")


@needs_tools
def test_crafted_env_path_is_ignored(ws, repo, run, tmp_path):
    assert run("addon", "add", repo.link, "--yes")[0] == 0
    reg = json.loads(addons.registry_path().read_text(encoding="utf-8"))
    reg[0]["env"] = str(tmp_path / "evil-env")
    addons.registry_path().write_text(json.dumps(reg), encoding="utf-8")
    assert "printer" not in addons.discover()


@needs_tools
def test_teammate_adds_the_listed_commit(ws, repo, run):
    assert run("addon", "add", repo.link, "--yes")[0] == 0
    commit = next(e for e in addons.registry() if e["name"] == "printer")["git"]["commit"]
    assert run("addon", "remove", "printer")[0] == 0
    assert run("addon", "uninstall", "printer")[0] == 0
    # what a teammate's clone holds: the add-on listed with its link and commit, nothing on this computer
    data = json.loads((ws / ".orch/addons.json").read_text(encoding="utf-8"))
    data["active"]["printer"] = {"version": "0.1.0", "source": {"git": repo.link, "commit": commit}}
    (ws / ".orch/addons.json").write_text(json.dumps(data), encoding="utf-8")
    repo.edit(MANIFEST, 'version = "0.1.0"', 'version = "0.3.0"')
    repo.push("newer")  # the teammate gets the listed commit, not the newest
    code, out, err = run("addon", "add", "printer", "--yes")  # a file names the code: --yes alone is no yes
    assert code == 2 and "--expect" in err + out
    assert not addons.installed_here("printer")
    h = (err + out).split("--expect ")[1].split()[0]
    code, out, err = run("addon", "add", "printer", "--yes", "--expect", h)
    assert code == 0, err
    e = next(e for e in addons.registry() if e["name"] == "printer")
    assert e["git"]["commit"] == commit and e["version"] == "0.1.0"


# ---------------------------------------------------------------- broken and unsafe: refused


@needs_tools
@pytest.mark.parametrize(
    ("change", "words"),
    [
        (lambda r: r.edit(MANIFEST, 'name = "printer"', 'name = "printer'), "cannot be read"),
        (lambda r: r.edit(MANIFEST, 'skill = "skills/orch-printer"', 'skill = "../../../etc"'),
         "cannot be added"),
        (lambda r: r.edit(MANIFEST, 'name = "printer"', 'name = "dashboard"'), "name of an add-on of orch"),
        (lambda r: r.edit(MANIFEST, 'name = "printer"', 'name = "ticket"'), "core command"),
        (lambda r: r.edit(MANIFEST, 'label = "Printer"', 'label = "<script>x</script>"'), "cannot be added"),
        (lambda r: (r.src / "addons/printer/uv.lock").unlink(), "no uv.lock"),
        (lambda r: os.symlink("/etc/passwd", r.src / "addons/printer/passwd"), "is a link"),
        (lambda r: r.edit("orch-marketplace.toml", 'path = "addons/printer"', 'path = "../outside"'),
         "valid name and path"),
        (lambda r: r.edit(MANIFEST, 'programs = ["lpstat"]', 'programs = "lpstat"'), "cannot be added"),
    ],
)  # fmt: skip
def test_broken_and_unsafe_are_refused(ws, repo, run, change, words):
    if os.name == "nt" and "link" in words:
        pytest.skip("symlinks need extra rights on Windows")
    change(repo)
    repo.push("break it")
    code, out, err = run("addon", "add", repo.link, "--yes")
    assert code == 2, out
    assert words in err + out
    assert not addons.installed_here("printer")
    assert not any((addons.home() / "addon-fetch").iterdir())  # the fetched copy is gone


@needs_tools
def test_several_addons_need_a_name(ws, repo, run):
    p = repo.src / "orch-marketplace.toml"
    p.write_text(
        p.read_text(encoding="utf-8") + '\n[[addon]]\nname = "scanner"\npath = "addons/scanner"\n',
        encoding="utf-8",
    )
    repo.push("two")
    code, out, err = run("addon", "add", repo.link, "--yes")
    assert code == 2 and "several add-ons: printer, scanner" in err + out
    code, out, err = run("addon", "add", repo.link + "#printer", "--preview")
    assert code == 0, err


@needs_tools
def test_same_name_from_another_link_is_refused(ws, repo, run, tmp_path):
    assert run("addon", "add", repo.link, "--yes")[0] == 0
    other = Repo(tmp_path / "other")
    code, out, err = run("addon", "add", other.link, "--yes")
    assert code == 2 and "already added from" in err + out


@needs_tools
def test_missing_version_is_said_plainly(ws, repo, run):
    code, out, err = run("addon", "add", repo.link + "@no-such-tag", "--preview")
    assert code == 2 and "no version 'no-such-tag'" in err + out


@needs_tools
def test_a_link_to_no_repository_is_no_sign_in(ws, run, tmp_path):
    """ORCH-6733: git also says "Could not read from remote repository", which was taken for a sign-in."""
    code, out, err = run("addon", "add", (tmp_path / "gibt-es-nicht.git").as_uri(), "--preview")
    assert code == 2 and "There is no repository at that link." in err + out and "sign in" not in err + out


def test_a_refused_sign_in_still_says_so():
    said = "git@h: Permission denied (publickey).\nfatal: Could not read from remote repository."
    assert "could not sign in" in addongit._fetch_words(128, said, None)


def test_snapshot_is_what_is_allowed(ws, repo):
    """The copy lives in the guarded home and only its allowed hash counts (addonsnap's rule)."""
    snap = addonsnap.snapshot(ws, repo.src / "addons" / "printer")
    assert not addonsnap.is_allowed(Path(snap["snapshot"]), snap["hash"])


# ---- New places: [[home_card]] and [[ticket_panel]] (ORCH-4320, second part)


def _places_manifest(tmp_path, extra: str):
    src = (
        Path(__file__).resolve().parents[2]
        / "marketplace"
        / "template"
        / "addons"
        / "printer"
        / "src"
        / "orch_printer"
    )
    d = tmp_path / "orch_printer"
    shutil.copytree(src, d)
    f = d / "orch-addon.toml"
    text = f.read_text()
    for table in ("[[home_card]]", "[[ticket_panel]]"):  # the template's own ones are replaced by the case
        if table in text:
            text = text[: text.index(table)]
    f.write_text(text + "\n" + extra)
    return addons.parse_manifest(f)


@pytest.mark.parametrize(
    "extra",
    [
        '[[home_card]]\ntitle = "Printer"\n',  # no args
        '[[home_card]]\ntitle = "Printer"\nargs = ["../x"]\n',
        '[[home_card]]\ntitle = "<b>"\nargs = ["card"]\n',
        '[[home_card]]\ntitle = "P"\nargs = ["card"]\nsize = "huge"\n',
        '[[home_card]]\ntitle = "P"\nargs = ["card"]\nrefresh = 5\n',
        '[[home_card]]\ntitle = "P"\nargs = ["card"]\noptional = "yes"\n',
        '[[home_card]]\ntitle = "P"\nargs = ["card"]\nhtml = "x"\n',
        "".join(f'[[home_card]]\ntitle = "P{i}"\nargs = ["card"]\n' for i in range(4)),
        '[[ticket_panel]]\ntitle = "Jobs"\nargs = ["panel"]\n',  # no {ticket}
        '[[ticket_panel]]\ntitle = "Jobs"\nargs = ["panel", "{ticket}", "{ticket}"]\n',
        '[[ticket_panel]]\ntitle = "Jobs"\nargs = ["panel", "{ticket}"]\nwhen = "all"\n',
        '[[ticket_panel]]\ntitle = "Jobs"\nargs = ["panel", "{ticket}"]\nwhen = ["Bad!"]\n',
    ],
)
def test_bad_places_are_refused(tmp_path, extra):
    with pytest.raises(Refused):
        _places_manifest(tmp_path, extra)


def test_places_get_their_defaults(tmp_path):
    m = _places_manifest(
        tmp_path,
        '[[home_card]]\ntitle = "Printer"\nargs = ["card", "--json"]\n\n'
        '[[ticket_panel]]\ntitle = "Print jobs"\nargs = ["panel", "{ticket}", "--json"]\n',
    )
    assert m["home_card"] == [
        {"title": "Printer", "args": ["card", "--json"], "size": "small", "refresh": 300, "optional": False}
    ]
    assert m["ticket_panel"] == [
        {"title": "Print jobs", "args": ["panel", "{ticket}", "--json"], "when": "ext"}
    ]


@pytest.mark.parametrize("marker", ["CLAUDECODE", "ORCH_RUN"])
def test_a_helper_cannot_install_or_update_from_a_link(tmp_path, monkeypatch, run, marker):
    """ORCH-5172: refused before anything is fetched, so neither git nor uv is needed."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".orch").mkdir()
    monkeypatch.setattr(addongit, "fetched", lambda *a, **k: pytest.fail("fetched the link"))
    monkeypatch.setenv(marker, "1")
    with pytest.raises(Refused, match="Only a person adds, updates or rolls back"):
        addongit.add(tmp_path, "https://example.invalid/repo.git", yes=True)
    with pytest.raises(Refused, match="Only a person"):
        addongit.add(tmp_path, "https://example.invalid/repo.git", yes=True, update=True)
    with pytest.raises(Refused, match="Only a person"):
        addongit.back(tmp_path, "printer", yes=True)
