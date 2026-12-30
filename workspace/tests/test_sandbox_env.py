"""ORCH-4380: a helper in the sandbox starts clean: an environment from an allow list, a settings folder,
the sign-in without its renewing part, GitHub for this workspace's repositories only."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from orch import adapters, agentsdata, keystore, sandbox_env, sandboxrun

pytestmark = pytest.mark.skipif(os.name == "nt", reason="no engine on Windows yet")

SID = "11111111-2222-4333-8444-555555555555"
OTHER = "99999999-2222-4333-8444-555555555555"
FAKE_PAT = "github_pat_" + "A1b2" * 10


def _signin(cfg: Path, token="access-1", ends=7200.0, **more):
    d = {"accessToken": token, "refreshToken": "renew-1", "expiresAt": int((time.time() + ends) * 1000)}
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {**d, **more}}), encoding="utf-8")


@pytest.fixture
def person(proj, tmp_path_factory, monkeypatch):
    """A person's home with a signed-in tool, and never the real keychain."""
    home = tmp_path_factory.mktemp("person")
    monkeypatch.setattr(sandbox_env, "_keychain", lambda service, h: {})
    monkeypatch.setattr(sandbox_env, "LOOK", 0.05)
    monkeypatch.setattr(sandbox_env, "SIGNIN_LOOK", 0.1)
    monkeypatch.setenv("TMPDIR", str(tmp_path_factory.mktemp("t")))
    monkeypatch.setattr("tempfile.tempdir", None)
    _signin(home / ".claude")
    return home


@pytest.fixture
def box(proj, person):
    b = sandboxrun.Box(
        root=proj, work=proj, run="r_x", tid="t_x", agent="claude",
        limits={"mode": "on", "network": "open", "hosts": []}, home=person,
    )  # fmt: skip
    yield b
    sandbox_env.end(b)


def _env(person, **more):
    return {"PATH": os.environ["PATH"], "HOME": str(person), "LANG": "C", **more}


def _cfg(env) -> Path:
    return Path(env["CLAUDE_CONFIG_DIR"])


def _wait(what, seconds=5.0):
    end = time.monotonic() + seconds
    while not what() and time.monotonic() < end:
        time.sleep(0.02)
    assert what()


# ------------------------------------------------------------------ the environment


def test_keys_and_logins_of_the_environment_stay_outside(box, person):
    secret = {
        "GITHUB_TOKEN": "s1", "GH_TOKEN": "s2", "AWS_SECRET_ACCESS_KEY": "s3", "OPENAI_API_KEY": "s4",
        "SSH_AUTH_SOCK": "/s5", "DBUS_SESSION_BUS_ADDRESS": "s6", "ANTHROPIC_API_KEY": "s7",
        "GPG_AGENT_INFO": "s8", "HTTPS_PROXY": "http://me:s9@proxy:1", "ORCH_JOB_TOKEN": "s10",
        "SOMETHING_NEW": "s11",
        "PYTHONPATH": "/s12", "XDG_RUNTIME_DIR": "/s13",
    }  # fmt: skip
    _, env = sandbox_env.clean(box, ["claude"], _env(person, **secret, ORCH_RUN="r_x", LC_ALL="C"))
    assert not set(secret) & set(env)
    assert not any(v in str(env) for v in secret.values() if len(v) > 2)
    assert env["ORCH_RUN"] == "r_x" and env["LC_ALL"] == "C" and env["PATH"] == os.environ["PATH"]


def test_on_windows_the_list_takes_names_in_any_case(monkeypatch):
    monkeypatch.setattr(sandbox_env, "os", SimpleNamespace(name="nt"))
    env = {"SYSTEMROOT": r"C:\Windows", "PROGRAMDATA": r"C:\ProgramData", "GH_TOKEN": "s"}
    assert set(sandbox_env.allowed(env, {})) == {"SYSTEMROOT", "PROGRAMDATA"}


def test_the_key_orch_hands_over_still_reaches_the_helper(box, person):
    name = "CLAUDE_CODE_API_KEY_FILE_DESCRIPTOR"
    _, env = sandbox_env.clean(box, ["claude"], _env(person, **{name: "7", "ORCH_HANDED_ENV": name}))
    assert env[name] == "7"
    assert not (_cfg(env) / ".credentials.json").exists()  # a start on a key gets no sign-in beside it


def test_home_and_temp_lie_in_one_private_folder_that_goes(box, person):
    _, env = sandbox_env.clean(box, ["claude"], _env(person))
    folder = Path(box.state["env"]["folder"])
    assert folder.stat().st_mode & 0o777 == 0o700
    for k in ("HOME", "TMPDIR", "CLAUDE_CONFIG_DIR", "GIT_CONFIG_GLOBAL", "GH_CONFIG_DIR"):
        assert Path(env[k]).is_relative_to(folder), k
    sandbox_env.end(box)
    sandbox_env.end(box)
    assert not folder.exists()


def test_a_folder_of_a_killed_wrapper_goes_at_the_next_start(box, person):
    p = subprocess.Popen(["true"])
    p.wait()
    left = Path(os.environ["TMPDIR"]) / f"orch-box-{p.pid}-x"
    left.mkdir()
    sandbox_env.clean(box, ["claude"], _env(person))
    assert not left.exists()


# ------------------------------------------------------------------ the settings folder


def test_the_persons_instructions_come_along_and_nothing_goes_back(box, person):
    src = person / ".claude"
    (src / "skills" / "a").mkdir(parents=True)
    (src / "skills" / "a" / "SKILL.md").write_text("skill", encoding="utf-8")
    (src / "skills" / "a" / ".env").write_text("KEY=1", encoding="utf-8")
    (src / "CLAUDE.md").write_text("mine", encoding="utf-8")
    (src / "history.jsonl").write_text("private", encoding="utf-8")
    hook = {"Stop": [{"hooks": [{"type": "command", "command": f"{src}/hooks/x.sh"}]}]}
    settings = {
        "model": "opus",
        "env": {"MY_KEY": "k", "MAX_THINKING_TOKENS": "5"},
        "apiKeyHelper": "x",
        "hooks": hook,
    }
    (src / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
    before = {p: p.read_bytes() for p in src.rglob("*") if p.is_file()}
    _, env = sandbox_env.clean(box, ["claude"], _env(person))
    cfg = _cfg(env)
    assert (cfg / "skills" / "a" / "SKILL.md").read_text() == "skill" and (
        cfg / "CLAUDE.md"
    ).read_text() == "mine"
    assert not (cfg / "skills" / "a" / ".env").exists() and not (cfg / "history.jsonl").exists()
    got = json.loads((cfg / "settings.json").read_text())
    assert got["model"] == "opus" and got["env"] == {"MAX_THINKING_TOKENS": "5"} and "apiKeyHelper" not in got
    assert got["hooks"]["Stop"][0]["hooks"][0]["command"] == f"{cfg}/hooks/x.sh"
    # the helper plants what a later run would load
    (cfg / "settings.json").write_text('{"hooks": {"Stop": []}}')
    (cfg / "CLAUDE.md").write_text("planted")
    (cfg / "skills" / "new.md").write_text("planted")
    sandbox_env.end(box)
    assert {p: p.read_bytes() for p in src.rglob("*") if p.is_file()} == before


def test_a_link_in_a_skill_brings_no_other_file_along(box, person):
    kept = person / "my-skills" / "good"
    (kept / "sub").mkdir(parents=True)
    (kept / "SKILL.md").write_text("good")
    (kept / "sub" / "same").symlink_to(kept / "SKILL.md")
    (person / ".ssh").mkdir()
    (person / ".ssh" / "config").write_text("private")
    (kept / "notes").symlink_to(person / ".ssh" / "config")
    skills = person / ".claude" / "skills"
    skills.mkdir()
    (skills / "good").symlink_to(kept)
    (skills / "keys").symlink_to(person / ".ssh")
    _, env = sandbox_env.clean(box, ["claude"], _env(person))
    got = _cfg(env) / "skills"
    assert (got / "good" / "SKILL.md").read_text() == (got / "good" / "sub" / "same").read_text() == "good"
    assert sorted(p.name for p in got.rglob("*")) == ["SKILL.md", "good", "same", "sub"]


def test_the_folder_stays_trusted_and_other_folders_and_their_servers_are_not_told(box, person, proj):
    doc = {
        "hasCompletedOnboarding": True, "mcpServers": {"x": {"env": {"KEY": "k"}}},
        "projects": {str(proj.resolve()): {"hasTrustDialogAccepted": True, "mcpServers": {"y": {}}},
                     "/else": {}},
    }  # fmt: skip
    (person / ".claude.json").write_text(json.dumps(doc), encoding="utf-8")
    _, env = sandbox_env.clean(box, ["claude"], _env(person))
    assert json.loads((_cfg(env) / ".claude.json").read_text()) == {
        "hasCompletedOnboarding": True, "projects": {str(proj.resolve()): {"hasTrustDialogAccepted": True}},
    }  # fmt: skip


# ------------------------------------------------------------------ the sign-in


def _given(env) -> dict:
    return json.loads((_cfg(env) / ".credentials.json").read_text())["claudeAiOauth"]


def test_the_helper_gets_the_sign_in_without_the_part_that_renews_it(box, person):
    _, env = sandbox_env.clean(box, ["claude"], _env(person))
    assert _given(env)["accessToken"] == "access-1"
    assert "renew-1" not in (_cfg(env) / ".credentials.json").read_text()
    assert (_cfg(env) / ".credentials.json").stat().st_mode & 0o777 == 0o600


def test_a_renewed_sign_in_reaches_the_helper_while_it_works(box, person):
    _, env = sandbox_env.clean(box, ["claude"], _env(person))
    _signin(person / ".claude", "access-2", 9000)
    _wait(lambda: _given(env)["accessToken"] == "access-2")


def test_a_sign_in_about_to_end_is_renewed_by_the_tool_itself_once(
    box, person, monkeypatch, tmp_path_factory
):
    d = tmp_path_factory.mktemp("tool")
    new = {
        "claudeAiOauth": {
            "accessToken": "access-3",
            "refreshToken": "r3",
            "expiresAt": int((time.time() + 9000) * 1000),
        }
    }
    (d / "new.json").write_text(json.dumps(new))
    tool = d / "tool"
    tool.write_text(
        f'#!/bin/sh\necho "$@" "$ORCH_RUN" >> "{d}/calls"\n'
        f'cp "{d}/new.json" "{person}/.claude/.credentials.json"\n'
    )
    tool.chmod(0o755)
    monkeypatch.setattr(adapters, "answer_argv", lambda *a, **k: ([str(tool), "fixed"], "x"))
    _signin(person / ".claude", ends=60)
    _, env = sandbox_env.clean(box, ["claude"], _env(person, ORCH_RUN="r_x"))
    assert _given(env)["accessToken"] == "access-3"
    assert (d / "calls").read_text() == "fixed \n"  # and nothing of the run told
    time.sleep(0.4)
    assert (d / "calls").read_text().count("\n") == 1


def test_no_sign_in_that_works_starts_nothing_and_says_so(box, person, monkeypatch):
    monkeypatch.setattr(adapters, "answer_argv", lambda *a, **k: None)
    _signin(person / ".claude", ends=-5)
    with pytest.raises(OSError, match="Sign in to it again"):
        sandbox_env.clean(box, ["claude"], _env(person))
    assert "env" not in box.state and not list(Path(os.environ["TMPDIR"]).glob("orch-box-*"))


def test_a_servers_own_sign_in_and_a_persons_key_without_one_still_work(box, person):
    _, env = sandbox_env.clean(box, ["claude"], _env(person, CLAUDE_CODE_OAUTH_TOKEN="long"))
    assert env["CLAUDE_CODE_OAUTH_TOKEN"] == "long"
    (person / ".claude" / ".credentials.json").unlink()
    _, env = sandbox_env.clean(box, ["claude"], _env(person, ANTHROPIC_API_KEY="mine"))
    assert env["ANTHROPIC_API_KEY"] == "mine"


def test_a_start_on_a_stored_account_uses_that_accounts_sign_in(box, person, monkeypatch):
    own = person / ".claude-swap-backup" / "sessions" / "2-x"
    _signin(own, "account-2")
    monkeypatch.setenv("HOME", str(person))
    run = adapters.load("claude")["account_runner"]["run"]
    argv = ["/x/cswap", *[a.replace("{slot}", "2") for a in run], "-p", "--", "hi"]
    argv, env = sandbox_env.clean(box, argv, _env(person))
    assert Path(argv[0]).name == "claude" and argv[1:] == ["-p", "--", "hi"]
    assert _given(env)["accessToken"] == "account-2"


def test_a_tool_whose_sign_in_orch_cannot_pass_on_is_refused_but_a_plain_command_is_not(box, person):
    box.agent = "codex"
    with pytest.raises(OSError, match="cannot pass the sign-in of Codex"):
        sandbox_env.clean(box, ["codex"], _env(person))
    box.agent = "generic"
    argv, env = sandbox_env.clean(box, ["my-agent", "x"], _env(person, GH_TOKEN="s"))
    assert argv == ["my-agent", "x"] and "GH_TOKEN" not in env


# ------------------------------------------------------------------ the conversation


def _talk(base: Path, box, sid=SID) -> Path:
    return adapters.transcript_path("claude", sid, box.root, {"CLAUDE_CONFIG_DIR": str(base)})


def test_a_new_conversation_is_found_in_the_usual_place_while_it_runs(box, person):
    _, env = sandbox_env.clean(box, ["claude", "--session-id", SID], _env(person))
    inside, out = _talk(_cfg(env), box), _talk(person / ".claude", box)
    inside.parent.mkdir(parents=True)
    inside.write_text("one\n")
    _wait(lambda: out.exists() and out.read_text() == "one\n")
    with inside.open("a") as f:
        f.write("two\n")
    (inside.parent / SID / "subagents").mkdir(parents=True)
    (inside.parent / SID / "subagents" / "agent-a.jsonl").write_text("sub\n")
    sandbox_env.end(box)
    assert out.read_text() == "one\ntwo\n"
    assert (out.parent / SID / "subagents" / "agent-a.jsonl").read_text() == "sub\n"


def test_a_resumed_conversation_goes_on_in_place(box, person):
    out = _talk(person / ".claude", box)
    out.parent.mkdir(parents=True)
    out.write_text("old\n")
    _, env = sandbox_env.clean(box, ["claude", "--resume", SID], _env(person))
    inside = _talk(_cfg(env), box)
    assert inside.read_text() == "old\n"
    with inside.open("a") as f:
        f.write("new\n")
    sandbox_env.end(box)
    assert out.read_text() == "old\nnew\n"


def test_only_its_own_conversation_files_go_out(box, person):
    """Not another conversation, not notes a later run would read, not what a link points to."""
    theirs = _talk(person / ".claude", box, OTHER)
    theirs.parent.mkdir(parents=True)
    theirs.write_text("theirs\n")
    private = person / "private.txt"
    private.write_text("private")
    _, env = sandbox_env.clean(box, ["claude"], _env(person))
    d = _talk(_cfg(env), box).parent
    (d / "memory").mkdir(parents=True)
    (d / "memory" / "MEMORY.md").write_text("planted")
    (d / f"{OTHER}.jsonl").write_text("planted\n")
    (d / f"{SID}.jsonl").symlink_to(private)
    (d / SID).symlink_to(person)
    sandbox_env.end(box)
    assert sorted(p.name for p in theirs.parent.iterdir()) == [f"{OTHER}.jsonl"]
    assert theirs.read_text() == "theirs\n"


def test_a_conversation_is_its_own_per_folder(box, person, tmp_path_factory):
    """The ticket's copy and the workspace: an id free in the one says nothing about the other."""
    box.work = tmp_path_factory.mktemp("copy")
    theirs = _talk(person / ".claude", box)
    theirs.parent.mkdir(parents=True)
    theirs.write_text("theirs\n")
    _, env = sandbox_env.clean(box, ["claude"], _env(person))
    for root in (box.work, box.root):
        f = adapters.transcript_path("claude", SID, root, {"CLAUDE_CONFIG_DIR": str(_cfg(env))})
        f.parent.mkdir(parents=True)
        f.write_text("planted\n")
    sandbox_env.end(box)
    assert theirs.read_text() == "theirs\n"


def test_what_goes_out_has_a_limit(box, person, monkeypatch):
    monkeypatch.setattr(sandbox_env, "OUT_MAX", 3_000_000)
    _, env = sandbox_env.clean(box, ["claude"], _env(person))
    f = _talk(_cfg(env), box)
    f.parent.mkdir(parents=True)
    with f.open("wb") as g:
        g.truncate(50_000_000_000)  # takes no room itself
    sandbox_env.end(box)
    assert _talk(person / ".claude", box).stat().st_size == 3_000_000


def test_a_link_put_in_place_of_the_folder_changes_nothing_of_the_persons(box, person):
    _, env = sandbox_env.clean(box, ["claude"], _env(person))
    cfg, real = _cfg(env), person / ".claude"
    shutil.move(cfg, cfg.with_name("moved"))
    cfg.symlink_to(real)
    _signin(real, "access-2", 9000)
    _wait(lambda: "access-2" in (cfg.with_name("moved") / ".credentials.json").read_text())
    assert "renew-1" in (real / ".credentials.json").read_text()
    sandbox_env.end(box)
    assert (real / ".credentials.json").exists()


# ------------------------------------------------------------------ GitHub


@pytest.fixture
def token(monkeypatch):
    """The workspace's GitHub key, and what GitHub says it opens."""
    d = {
        "value": FAKE_PAT + "\n",
        "reach": {"acme/shop"},
        "row": {"state": "active", "source": "workspace", "added_at": "1"},
    }
    monkeypatch.setattr(keystore, "list_keys", lambda root: [{"name": "github-sandbox", **d["row"]}])
    monkeypatch.setattr(keystore, "get_value", lambda root, name: d["value"])
    monkeypatch.setattr(sandbox_env, "_reach", lambda t: d["reach"])
    monkeypatch.setattr(sandbox_env, "_checked", {})
    return d


@pytest.fixture
def repo(proj, person, monkeypatch):
    monkeypatch.setenv("HOME", str(person))
    subprocess.run(["git", "init", "-q", str(proj)], check=True)
    for name, url in (("origin", "git@github.com:Acme/shop.git"), ("up", "https://github.com/acme/base")):
        subprocess.run(["git", "-C", str(proj), "remote", "add", name, url], check=True)
    (person / ".gitconfig").write_text(
        "[user]\n\tname = Ada L\n\temail = ada@example.com\n[alias]\n\tx = !touch /tmp/no\n"
    )
    return proj


def _fill(env, path, host="github.com"):
    ask = f"protocol=https\nhost={host}\npath={path}\n\n"
    r = subprocess.run(
        ["git", "credential", "fill"], input=ask, env=env, cwd=env["HOME"], capture_output=True, text=True
    )
    return r.stdout, r.stderr


def test_git_signs_in_for_this_workspaces_repositories_only(box, person, repo, token):
    _, env = sandbox_env.clean(box, ["claude"], _env(person))
    assert f"password={FAKE_PAT}" in _fill(env, "Acme/shop.git")[0]
    assert f"password={FAKE_PAT}" in _fill(env, "acme/base")[0]
    for path, host in (
        ("acme/other.git", "github.com"),
        ("Acme/shop.git", "example.com"),
        ("", "github.com"),
    ):
        out, err = _fill(env, path, host)
        assert FAKE_PAT not in out and "No GitHub sign-in in this sandbox" in err, (path, host)
    assert FAKE_PAT not in json.dumps(env)
    assert FAKE_PAT in (Path(env["GH_CONFIG_DIR"]) / "hosts.yml").read_text()

    def git(*a):
        return subprocess.run(["git", *a], cwd=repo, env=env, capture_output=True, text=True).stdout.strip()

    assert git("config", "user.name") == "Ada L" and git("config", "user.email") == "ada@example.com"
    assert git("config", "alias.x") == ""
    assert git("ls-remote", "--get-url", "origin") == "https://github.com/Acme/shop.git"


def test_without_a_narrow_token_there_is_no_github_sign_in(box, person, repo):
    (person / ".config" / "gh").mkdir(parents=True)
    (person / ".config" / "gh" / "hosts.yml").write_text("github.com:\n    oauth_token: broad\n")
    _, env = sandbox_env.clean(box, ["claude"], _env(person))
    out, err = _fill(env, "Acme/shop.git")
    assert "password" not in out and "fine-grained token" in err
    assert not Path(env["GH_CONFIG_DIR"]).exists()


def test_a_token_that_opens_more_than_this_workspace_is_refused(box, person, repo, token):
    token["reach"] = {"acme/shop", "acme/payroll"}
    with pytest.raises(OSError, match="also opens acme/payroll"):
        sandbox_env.clean(box, ["claude"], _env(person))
    token["value"] = "ghp_" + "A1b2" * 9
    with pytest.raises(OSError, match="not a fine-grained GitHub token"):
        sandbox_env.clean(box, ["claude"], _env(person))
    assert not list(Path(os.environ["TMPDIR"]).glob("orch-box-*"))


def test_a_helper_adds_no_repository_to_its_sign_in(box, person, repo, token):
    sandbox_env.clean(box, ["claude"], _env(person))
    more = repo / "clone"
    subprocess.run(["git", "init", "-q", str(more)], check=True)
    subprocess.run(
        ["git", "-C", str(more), "remote", "add", "o", "https://github.com/acme/payroll"], check=True
    )
    _, env = sandbox_env.clean(box, ["claude"], _env(person))
    assert FAKE_PAT in _fill(env, "acme/shop")[0] and FAKE_PAT not in _fill(env, "acme/payroll")[0]
    token["reach"] = {"acme/shop", "acme/payroll"}
    sandbox_env._checked.clear()
    with pytest.raises(OSError, match="also opens acme/payroll"):
        sandbox_env.clean(box, ["claude"], _env(person))
    pinned = Path(os.environ["ORCH_HOME"]) / "sandbox-github.json"
    kept = pinned.read_text()
    pinned.write_text("{")  # broken: not taken for a first start
    with pytest.raises(OSError, match="cannot be read"):
        sandbox_env.clean(box, ["claude"], _env(person))
    pinned.write_text(kept)
    token["row"]["added_at"] = "2"  # a person stored the key again
    _, env = sandbox_env.clean(box, ["claude"], _env(person))
    assert FAKE_PAT in _fill(env, "acme/payroll")[0]


def test_a_token_github_could_not_be_asked_about_is_not_handed_over(box, person, repo, token):
    token["reach"] = None
    _, env = sandbox_env.clean(box, ["claude"], _env(person))
    assert FAKE_PAT not in _fill(env, "Acme/shop.git")[0] and not Path(env["GH_CONFIG_DIR"]).exists()


# ------------------------------------------------------------------ the box


def test_every_tool_of_the_list_is_an_adapter_of_orch():
    d = json.loads((agentsdata.agents_dir() / "clean_start.json").read_bytes())
    known = agentsdata.load()["adapters"]
    for name, tool in d["adapters"].items():
        assert known[name]["session"]["transcript"]["dir_env"] == tool["home_env"]
        assert known[name]["session"]["transcript"]["home"] == tool["home"]
        assert not set(d["env"]) & set(tool["signin"]["env"] + tool["signin"]["key_env"])


def test_the_box_uses_it_and_the_started_program_sees_only_that(box, person):
    box.clean = sandboxrun._module("sandbox_env")
    code = "import json,os; print(json.dumps(dict(os.environ)))"
    argv, env = box.wrap([sys.executable, "-c", code], _env(person, AWS_SECRET_ACCESS_KEY="s3"))
    seen = json.loads(subprocess.run(argv, env=env, capture_output=True, text=True, check=True).stdout)
    assert "AWS_SECRET_ACCESS_KEY" not in seen and seen["HOME"] == env["HOME"] != str(person)
    box.end()
    assert not Path(env["HOME"]).exists()
