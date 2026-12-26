"""orch config / orch agents / the agent question at orch init."""

import json
import os
import stat
import sys

import pytest

from orch import config


def _toml(proj):
    return (proj / ".orch" / "config.toml").read_text(encoding="utf-8")


def test_set_key_keeps_everything_else(proj):
    p = proj / ".orch" / "config.toml"
    p.parent.mkdir()
    p.write_text(
        '# mine\n[scheduler]\ninterval = 60\n\n[workspace]\nagent = "a"  # old\nother = 1\n\n[x]\ny = 2\n'
    )
    config.set_key(proj, "workspace", "agent", "b")
    t = _toml(proj)
    assert (
        'agent = "b"' in t
        and "# mine" in t
        and "interval = 60" in t
        and "other = 1" in t
        and "[x]\ny = 2" in t
    )
    config.set_key(proj, "workspace", "mode", "z")
    assert config.read(proj)["workspace"] == {"agent": "b", "other": 1, "mode": "z"}
    config.set_key(proj, "agents.n", "adapter", "generic")
    assert config.read(proj)["agents"]["n"] == {"adapter": "generic"} and config.read(proj)["x"] == {"y": 2}


def test_add_agent_and_choose_it(proj, run):
    code, out, _ = run("config", "agent", "add", "my-agent", "--command", 'my-agent --prompt "{prompt}"')
    assert code == 0 and out.splitlines()[0] == "Added my-agent (starts fresh each run; no live steps)."
    assert run("config", "set", "workspace.agent", "my-agent")[0] == 0
    assert config.agent_name(proj) == "my-agent"
    assert config.agent_entries(proj)["my-agent"] == {
        "adapter": "generic",
        "command": 'my-agent --prompt "{prompt}"',
    }
    code, out, _ = run("config", "get", "workspace.agent")
    assert out.strip() == "my-agent"
    code, out, err = run("config", "set", "workspace.agent", "nobody")
    assert code == 2 and "No helper called 'nobody'" in err


@pytest.mark.parametrize("mark", [{"CLAUDECODE": "1"}, {"ORCH_RUN": "r_abc12345"}])
def test_a_helper_neither_adds_a_helper_command_nor_picks_one(proj, run, monkeypatch, mark):
    """ORCH-5173: adding also allowed the command, so a helper could give itself a new one to start."""
    assert run("config", "agent", "add", "mine", "--command", "mine {prompt}")[0] == 0
    assert run("config", "set", "workspace.agent", "claude")[0] == 0
    before = (proj / ".orch" / "config.toml").read_text()
    for k, v in mark.items():
        monkeypatch.setenv(k, v)
    for cmd in (
        ("config", "agent", "add", "evil", "--command", "evil {prompt}", "--by", "human:sam"),
        ("config", "agent", "mine", "--by", "human:sam"),
        ("config", "set", "workspace.agent", "mine"),
    ):
        code, _, err = run(*cmd)
        assert code == 2 and "Only a person" in err and "orch ask" in err, cmd
    assert (proj / ".orch" / "config.toml").read_text() == before


def test_config_refuses_bad_input(proj, run):
    assert run("config", "agent", "add", "Bad Name", "--command", "x")[0] == 2
    assert run("config", "agent", "add", "okname")[0] == 2  # no command
    assert not (proj / ".orch" / "config.toml").exists()


def _stub(bindir, name, version):
    p = bindir / name
    p.write_text(f"#!/bin/sh\necho '{name} {version}'\n")
    p.chmod(p.stat().st_mode | stat.S_IEXEC)


@pytest.fixture
def fake_path(tmp_path, monkeypatch):
    d = tmp_path / "fakebin"
    d.mkdir()
    monkeypatch.setenv("PATH", str(d) + os.pathsep + "/usr/bin" + os.pathsep + "/bin")
    return d


@pytest.mark.skipif(os.name == "nt", reason="shell script stubs")
def test_orch_agents_lists_found_and_chosen(proj, run, fake_path):
    _stub(fake_path, "claude", "2.1.318")
    _stub(fake_path, "codex", "0.163.0")
    _stub(fake_path, "copilot", "1.0.114")
    run("config", "agent", "add", "my-agent", "--command", "my-agent --prompt {prompt}")
    run("config", "set", "workspace.agent", "my-agent")
    code, out, _ = run("agents")
    lines = out.splitlines()
    assert code == 0
    assert lines[0].split() == [
        "claude",
        "found",
        "2.1.318",
        "continue,",
        "live",
        "session,",
        "live",
        "steps,",
        "helpers,",
        "usage",
    ]
    assert lines[1].split() == ["codex", "found", "0.163.0", "continue"]
    assert lines[2].split() == ["copilot", "found", "1.0.114", "continue"]
    assert lines[3].split() == ["my-agent", "your", "command", "fresh", "each", "run"]
    assert lines[4] == "* my-agent does the work here"
    code, out, _ = run("agents", "--json")
    rows = {r["name"]: r for r in json.loads(out)}
    assert rows["my-agent"]["chosen"] and rows["claude"]["found"] and not rows["claude"]["chosen"]
    # ORCH-362: the Start choice offers a model only for a tool orch passes the ticket's model to
    assert rows["claude"]["models"] is True and rows["my-agent"]["models"] is False
    assert rows["copilot"]["models"] is True
    # ORCH-4899: every built-in tool names its own install page, so Settings can link it while it is not found
    assert all(rows[n]["install_url"].startswith("https://") for n in ("claude", "codex", "copilot"))
    assert rows["my-agent"]["install_url"] is None


def test_orch_agents_nothing_found_nothing_chosen(proj, run, fake_path):
    code, out, _ = run("agents")
    assert (
        "not found" in out and "No agent chosen here. Pick one: orch config set workspace.agent <name>" in out
    )


@pytest.mark.skipif(os.name == "nt", reason="shell script stubs")
def test_init_yes_takes_first_found(proj, run, fake_path):
    _stub(fake_path, "codex", "0.163.0")
    code, out, err = run("init", "--yes")
    # the output is in the message: run 46063443606 failed here with exit 2 and nothing to say why (ORCH-2395)
    assert code == 0 and "Helper      Codex\n" in out, (code, out, err)
    assert config.agent_name(proj) == "codex"
    code, out, _ = run("init", "--yes")  # asked once: the second run keeps it
    assert "Helper      Codex\n" in out and _toml(proj).count("agent =") == 1


def _signed_out_claude(bindir):
    """A Claude Code stub that answers its login check with "not signed in"."""
    p = bindir / "claude"
    p.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = auth ]; then echo \'{"loggedIn": false}\'; exit 1; fi\n'
        "echo 'claude 2.0.0'\n"
    )
    p.chmod(p.stat().st_mode | stat.S_IEXEC)


@pytest.mark.skipif(os.name == "nt", reason="shell script stubs")
def test_init_yes_prefers_a_signed_in_helper(proj, run, fake_path):
    """ORCH-4159 (e2e r12 #3): init --yes took the first found helper even signed out; the first Home was
    blocked. A signed-in one found later wins, and init ends with why and how to use the other (ORCH-4460)."""
    _signed_out_claude(fake_path)
    _stub(fake_path, "codex", "0.163.0")  # exits 0: its login check says signed in
    code, out, err = run("init", "--yes")
    assert code == 0 and "Helper      Codex\n" in out, (code, out, err)
    assert config.agent_name(proj) == "codex" and "not signed in yet" not in out
    assert (
        "Claude is installed too but not signed in, so orch picked Codex. To use Claude: "
        "run claude auth login, then run orch config set workspace.agent claude"
    ) in out


@pytest.mark.skipif(os.name == "nt", reason="shell script stubs")
def test_init_yes_says_when_no_helper_is_signed_in(proj, run, fake_path):
    """ORCH-4159: none signed in: init keeps the first found and says so after its name."""
    _signed_out_claude(fake_path)
    code, out, err = run("init", "--yes")
    assert code == 0 and config.agent_name(proj) == "claude", (code, out, err)
    # ORCH-4891: the line names the command to pick another helper, and no Settings page (R1.1)
    line = "(not signed in yet: run claude auth login, or pick another helper: orch config agent <name>)"
    assert line in out and "Settings >" not in out, out
    assert out.rstrip().endswith("Next: sign in to your helper first: claude auth login"), out


def test_the_starter_task_names_the_settings_page_as_it_is_called():
    from orch import init

    assert "(Settings > This workspace)" in init.STARTER_NOTE and "General" not in init.STARTER_NOTE


@pytest.mark.skipif(os.name == "nt", reason="shell script stubs")
def test_init_names_the_sign_in_before_the_starter_task(proj, run, fake_path):
    """ORCH-4887: "Next: ... orch run start" stood right under "is not signed in yet"."""
    _signed_out_claude(fake_path)
    code, out, err = run("init", "--yes", "--starter")
    assert code == 0 and "Starter task" in out, (code, out, err)
    assert "orch run start" not in out
    assert out.rstrip().endswith("Next: sign in to your helper first: claude auth login")


def test_init_nothing_found(proj, run, fake_path):
    code, out, _ = run("init", "--yes")
    assert code == 0 and "Helper      none found yet (optional: install one from orch agents, then" in out
    assert config.agent_name(proj) is None


@pytest.mark.skipif(os.name == "nt", reason="shell script stubs")
def test_init_asks_found_agents_and_other(proj, run, fake_path, monkeypatch):
    _stub(fake_path, "claude", "2.1.318")
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    answers = iter(["2", "", "my-agent --prompt {prompt}", ""])  # the last: your name, skipped
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    code, out, _ = run("init")
    assert code == 0
    assert "Which helper does the work?" in out and "1) Claude  (found, 2.1.318)" in out
    assert "2) Other: type its command" in out and "Helper      my-agent (starts fresh each run" in out
    assert config.agent_entries(proj)["my-agent"]["command"] == "my-agent --prompt {prompt}"
    assert config.agent_name(proj) == "my-agent"
    for word in ("add-on", "scheduler", "relay", "publish"):
        assert word not in out.split("Which helper")[1].lower()


def test_command_from_settings_prints_its_notice_once(proj, run):
    cmd = "my-agent --prompt {prompt}"
    assert config.first_use_notice(cmd) == f"Using agent command from this folder's settings: {cmd}"
    assert config.first_use_notice(cmd) is None
    assert config.first_use_notice(cmd + " --other").startswith("Using agent command")


def test_cannot_add_an_agent_named_like_a_builtin(proj, run):
    code, _, err = run("config", "agent", "add", "claude", "--command", "x {prompt}")
    assert code == 2 and "built-in" in err and not (proj / ".orch" / "config.toml").exists()


def test_array_lines_are_not_tables_and_del_is_escaped(proj):
    p = proj / ".orch" / "config.toml"
    p.parent.mkdir()
    p.write_text('[x]\nlist = [\n  [1, 2]\n]\ntext = """\n[workspace]\n"""\n[workspace]\nagent = "a"\n')
    config.set_key(proj, "workspace", "agent", "b\x7fc")
    t = p.read_text(encoding="utf-8")
    assert "\x7f" not in t and config.read(proj)["workspace"]["agent"] == "b\x7fc"
    assert config.read(proj)["x"]["list"] == [[1, 2]] and config.read(proj)["x"]["text"] == "[workspace]\n"
    assert not list(p.parent.glob("*.tmp"))


def test_init_other_asks_a_name_and_keeps_existing(proj, run, fake_path, monkeypatch):
    config.add_agent(proj, "my-agent", "old {prompt}", approve=True)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    answers = iter(["y", "", "new {prompt}"])  # none found: yes to adding one by its command
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    code, _, err = run("init")
    assert code == 2 and "already a helper called 'my-agent'" in err
    assert config.agent_entries(proj)["my-agent"]["command"] == "old {prompt}"


def test_cannot_add_an_agent_that_already_exists(proj, run):
    assert run("config", "agent", "add", "my-agent", "--command", "first {prompt}")[0] == 0
    code, _, err = run("config", "agent", "add", "my-agent", "--command", "second {prompt}")
    assert code == 2 and "already set up" in err
    assert config.agent_entries(proj)["my-agent"]["command"] == "first {prompt}"


# ---------------------------------------------------------------- orch agents test


def _script(tmp_path, body):
    p = tmp_path / "fake-agent.py"
    p.write_text(body)
    return f"{sys.executable} {p} {{prompt}}"


def test_agents_test_passes_and_writes_nothing(proj, run, capsys):
    cmd = _script(proj, "import sys; print('ok')")
    run("config", "agent", "add", "fake", "--command", cmd)
    capsys.readouterr()
    before = sorted(p.name for p in (proj / ".orch").rglob("*"))
    with pytest.raises(SystemExit) as e:
        run("agents", "test", "fake")
    assert e.value.code == 0
    assert "fake answered in" in capsys.readouterr().out
    assert sorted(p.name for p in (proj / ".orch").rglob("*")) == before


def test_agents_test_json_and_stdin(proj, run, capsys):
    cmd = f'{sys.executable} -c "import sys; print(sys.stdin.read())"'
    run("config", "agent", "add", "fake", "--command", cmd, "--prompt-via", "stdin")
    capsys.readouterr()
    with pytest.raises(SystemExit) as e:
        run("agents", "test", "fake", "--json")
    assert e.value.code == 0
    r = json.loads(capsys.readouterr().out)
    assert r["ok"] and r["name"] == "fake"


def test_agents_test_failed_command_shows_first_stderr_line(proj, run, capsys):
    cmd = _script(proj, "import sys; sys.stderr.write('boom one\\nsecond\\n'); sys.exit(3)")
    run("config", "agent", "add", "fake", "--command", cmd)
    capsys.readouterr()
    with pytest.raises(SystemExit) as e:
        run("agents", "test", "fake")
    assert e.value.code == 1
    assert capsys.readouterr().out.strip() == "The command failed: boom one"


def test_agents_test_timeout(proj, run, capsys, monkeypatch):
    from orch import cli_config

    monkeypatch.setattr(cli_config, "TEST_TIMEOUT", 1)
    cmd = _script(proj, "import time; time.sleep(30)")
    run("config", "agent", "add", "fake", "--command", cmd)
    capsys.readouterr()
    with pytest.raises(SystemExit) as e:
        run("agents", "test", "fake")
    assert e.value.code == 1
    assert capsys.readouterr().out.strip() == "No answer within 1 s."


def test_agents_test_not_installed_and_unknown(proj, run, capsys, fake_path):
    with pytest.raises(SystemExit) as e:
        run("agents", "test", "codex")
    assert e.value.code == 1
    assert capsys.readouterr().out.strip() == "Codex is not installed."
    code, _, err = run("agents", "test", "nobody")
    assert code == 2 and "No helper called" in err


RESERVED = [
    ("focus", "live_session", True, False),
    ("focus", "session_typing", True, False),  # on by default (owner pick B a of ORCH-2188, ORCH-2314)
    ("focus", "terminal_typing", False, True),
    ("record", "keep_days", 90, 30),  # an allowed value (others are snapped: test_insights_settings.py)
    ("record", "max_mb", 2048, 512),
    ("insights", "share_counts", True, False),
    ("insights", "share_names", False, True),
]


@pytest.mark.parametrize("section,key,default,valid", RESERVED)
def test_reserved_config(proj, section, key, default, valid):
    # the FILE parsing; record_* / insights_* are the effective values (with the person's record), tested in
    # test_insights_settings.py
    def getter(root):
        # the focus getters are the file value itself (session_typing fails closed: its own test below)
        if section == "focus" and key != "session_typing":
            assert getattr(config, f"{section}_{key}")(root) == config.file_value(root, section, key)
        return config.file_value(root, section, key)

    assert getter(None) == default
    assert getter(proj) == default
    config.set_key(proj, section, key, valid)
    assert getter(proj) == valid
    wrong = ['"wrong"', "[]", "{}", "1.5", "1" if isinstance(default, bool) else "true"]
    for value in wrong:
        config.path(proj).write_text(f"[{section}]\n{key} = {value}\n")
        assert getter(proj) == default
    if not isinstance(default, bool):  # a whole number <= 0 means "as little as possible": the floor (L2)
        floor = config.RETENTION_FLOOR[config._RETENTION_SETTINGS[(section, key)]]
        for value in ("0", "-1"):
            config.path(proj).write_text(f"[{section}]\n{key} = {value}\n")
            assert getter(proj) == floor < default
    config.path(proj).write_text("invalid toml [")
    assert getter(proj) == default
    config.path(proj).write_text(f"{section} = 4\n")
    assert getter(proj) == default


def test_the_retired_focus_preview_key_reads_without_error_and_goes_on_the_next_save(proj, run):
    """ORCH-816: the new Focus is the only Focus; the old switch is no setting any more. A config file that
    still has it is read as before, `orch config` does not know the key, and the next save drops it (other
    keys stay)."""
    (proj / ".orch").mkdir(exist_ok=True)
    cfg = proj / ".orch" / "config.toml"
    cfg.write_text("[focus]\npreview = true\nsession_typing = false\n\n[workflow]\nreviewer = true\n")
    assert config.focus_session_typing(proj) is False and config.reviewer_on(proj) is True
    for argv in (("get", "focus.preview"), ("set", "focus.preview", "on")):
        with pytest.raises(SystemExit) as e:
            run("config", *argv)
        assert e.value.code == 2
    assert "preview" in cfg.read_text()  # a refused set writes nothing
    assert run("config", "set", "focus.session_typing", "on")[0] == 0
    text = cfg.read_text()
    assert "preview" not in text and "session_typing = true" in text and "reviewer = true" in text
    config.set_key(proj, "workflow", "reviewer", False)  # a save in another table drops it too
    cfg.write_text("[focus]\npreview = false\n[workflow]\nreviewer = true\n")
    config.set_key(proj, "workflow", "reviewer", False)
    assert "preview" not in cfg.read_text() and "[focus]" in cfg.read_text()
    tricky = '[focus]\npreview = [\n  true,\n]\nnote = """\npreview = 1\n"""\n[workflow]\nreviewer = true\n'
    # a value over several lines, or the words inside a text: left alone, the file stays valid
    cfg.write_text(tricky)
    config.set_key(proj, "workflow", "reviewer", False)
    assert cfg.read_text() == tricky.replace("reviewer = true", "reviewer = false")


def test_typing_into_the_helpers_screen_is_on_by_default_and_a_broken_file_never_turns_it_on(proj):
    """ORCH-2314 (owner pick B a of ORCH-2188): on with no setting; watch only is a setting. A file that
    cannot be read, or a value that is not true / false, counts as watch only, so a person who turned
    typing off never gets it back through a damaged file."""
    assert config.focus_session_typing(None) is True
    assert config.focus_session_typing(proj) is True
    config.set_key(proj, "focus", "session_typing", False)
    assert config.focus_session_typing(proj) is False
    for text in ('[focus]\nsession_typing = "wrong"\n', "[focus]\nsession_typing = 1\n", "invalid toml ["):
        config.path(proj).write_text(text)
        assert config.focus_session_typing(proj) is False, text
    config.path(proj).write_text("[focus]\nlive_session = true\n")
    assert config.focus_session_typing(proj) is True


def test_focus_session_typing_is_a_plain_setting(proj, run):
    assert run("config", "get", "focus.session_typing")[1].strip() == "True"
    code, out, _ = run("config", "set", "focus.session_typing", "on")
    assert code == 0 and "typing into the helper's screen is on" in out
    assert config.focus_session_typing(proj) is True
    assert json.loads(run("config", "get", "focus.session_typing", "--json")[1]) == {
        "focus.session_typing": True
    }
    assert run("config", "set", "focus.session_typing", "off")[0] == 0
    assert config.focus_session_typing(proj) is False
    assert run("config", "set", "focus.session_typing", "maybe")[0] == 2


def test_the_plain_terminal_has_its_own_typing_switch_off_by_default(proj, run):
    """Owner, ORCH-261: the plain terminal is a shell; typing into it has its own switch."""
    assert run("config", "get", "focus.terminal_typing")[1].strip() == "False"
    assert run("config", "set", "focus.session_typing", "on")[0] == 0
    assert config.focus_terminal_typing(proj) is False  # helper typing on leaves the shell closed
    code, out, _ = run("config", "set", "focus.terminal_typing", "on")
    assert code == 0 and "typing into the plain terminal is on" in out
    assert config.focus_terminal_typing(proj) is True
    assert run("config", "set", "focus.terminal_typing", "off")[0] == 0
    assert config.focus_terminal_typing(proj) is False
    assert run("config", "set", "focus.terminal_typing", "maybe")[0] == 2


def test_crash_while_replacing_keeps_the_old_config(proj, monkeypatch):
    p = proj / ".orch" / "config.toml"
    p.parent.mkdir()
    p.write_text('[workspace]\nagent = "a"\n', encoding="utf-8")
    before = p.read_bytes()

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(config.procs, "replace", boom)
    with pytest.raises(OSError):
        config.set_key(proj, "workspace", "agent", "b")
    assert p.read_bytes() == before
    assert [x.name for x in p.parent.iterdir() if x.name != "run"] == ["config.toml"]  # run: the lock


_WRITER = """
import sys
from pathlib import Path
from orch import config
root, i = Path(sys.argv[1]), int(sys.argv[2])
for n in range(15):
    config.set_key(root, "t", f"k{i}_{n}", n)
"""


def test_two_config_writes_at_once_keep_every_key(proj):
    """ORCH-3719: the read, change and replace of config.toml happen under one lock: four writers at once
    keep all 60 keys (before: about a third were lost)."""
    import subprocess

    procs = [subprocess.Popen([sys.executable, "-c", _WRITER, str(proj), str(i)]) for i in range(4)]
    assert all(p.wait(timeout=120) == 0 for p in procs)
    got = config.read(proj)["t"]
    assert len(got) == 60 and got["k3_14"] == 14


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="chmod 000 does not stop this reader")
def test_an_unreadable_permissions_file_is_never_wiped(proj, tmp_path):
    """ORCH-3719: a permissions.json that is there but can't be read right now refuses the write; before, it
    was read as empty and the write dropped every other workspace's entry."""
    other = tmp_path / "other ws"
    other.mkdir()
    config.set_permissions(other, "full")
    config._copies_set(other, "copies", "always")
    files = (config._perm_file(), config._copies_file())
    for p in files:
        p.chmod(0)
    try:
        with pytest.raises(config.Refused, match="could not read"):
            config.set_permissions(proj, "ask")
        with pytest.raises(config.Refused, match="could not read"):
            config._copies_set(proj, "copies", "off")
    finally:
        for p in files:
            p.chmod(0o600)
    config.set_permissions(proj, "ask")
    config._copies_set(proj, "copies", "off")
    assert config.permissions(other) == "full" and config.permissions(proj) == "ask"
    assert config._copies_get(other, "copies") == "always" and config._copies_get(proj, "copies") == "off"


def _yes_file():
    from orch import addons

    return next(addons.home().glob("agent-*.json"))


def test_two_agent_yeses_at_once_keep_both(proj):
    """ORCH-3855: approve_agent read, changed and replaced the agent yes file with no lock, so two answers
    at once could drop one (the ORCH-3719 race). Four writers at once keep all 60."""
    from concurrent.futures import ThreadPoolExecutor

    def approve(i):  # threads (the faked home lives in this process); each opens the lock file itself
        for n in range(15):
            config.approve_agent(proj, f"a{i}-{n}", {"adapter": "claude", "command": f"run {i} {n}"})

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(approve, range(4)))
    lock = _yes_file().with_name(f".{_yes_file().stem}.lock")
    assert lock.is_file()  # a name the helpers' deny rule for the yes file covers (agents/base.json)
    assert len(json.loads(_yes_file().read_text(encoding="utf-8"))) == 60  # every one of the 60 stays
    for i in range(4):
        for n in range(15):
            assert config.agent_approved(proj, f"a{i}-{n}", {"adapter": "claude", "command": f"run {i} {n}"})


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="chmod 000 does not stop this reader")
def test_an_unreadable_agent_yes_file_is_never_wiped(proj):
    """ORCH-3855: an agent yes file that can't be read right now refuses; before, it was read as
    empty and the write dropped every other entry."""
    e = {"adapter": "claude", "command": "x"}
    config.approve_agent(proj, "first", e)
    p = _yes_file()
    p.chmod(0)
    try:
        with pytest.raises(config.Refused, match="could not read"):
            config.approve_agent(proj, "second", e)
    finally:
        p.chmod(0o600)
    assert config.agent_approved(proj, "first", e)


def test_a_config_saved_with_a_byte_order_mark_reads(proj):
    """ORCH-3724: Notepad and Set-Content -Encoding utf8 write a BOM; config.toml then read as 'not valid
    TOML' and about ten getters silently used their defaults."""
    p = proj / ".orch" / "config.toml"
    p.parent.mkdir(exist_ok=True)
    p.write_bytes(b'\xef\xbb\xbf[workspace]\nagent = "a"\n')
    assert config.read(proj)["workspace"]["agent"] == "a"
    config.set_key(proj, "workspace", "agent", "b")
    assert config.read(proj)["workspace"]["agent"] == "b"
    p.write_bytes(b"[workspace\n")
    with pytest.raises(config.Refused, match="UTF-8"):
        config.read(proj)


def test_a_byte_order_mark_does_not_lose_the_time_zone(tmp_path):
    """ORCH-5500: Notepad's mark in config.toml: every reader takes the zone, not only config.read."""
    from orch import chat, config

    p = config.path(tmp_path)
    p.parent.mkdir(parents=True)
    p.write_text('[workspace]\ntz = "Pacific/Auckland"\n', encoding="utf-8-sig")
    assert config.read(tmp_path)["workspace"]["tz"] == str(chat.tz_of(tmp_path)) == "Pacific/Auckland"
