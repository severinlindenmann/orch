"""ORCH-6495: a yes for an agent command that runs a file of the folder covers what the file holds."""

import hashlib
import json
import os

import pytest

from orch import addons, agentscript, config, runs


def entry(command="./scripts/agent.sh {prompt}", **more):
    return {"adapter": "generic", "command": command, **more}


@pytest.fixture
def script(proj):
    p = proj / "scripts" / "agent.sh"
    p.parent.mkdir()
    p.write_text("echo one\n", encoding="utf-8")
    return p


def before(root, name, e):
    """The key as orch wrote it before this change, spelled out here on purpose."""
    doc = [
        str(root.resolve()),
        name,
        e.get("adapter"),
        e.get("command"),
        e.get("interactive"),
        e.get("prompt"),
    ]
    return hashlib.sha256(json.dumps(doc).encode()).hexdigest()


def yes_file():
    return next(addons.home().glob("agent-*.json"))


def kept():
    return json.loads(yes_file().read_text(encoding="utf-8"))


def keep(*keys):
    config.approve_agent(addons.home(), "any", entry("x"))  # makes the file
    yes_file().write_text(json.dumps(list(keys)), encoding="utf-8")


@pytest.mark.parametrize(
    "command",
    [
        "./scripts/agent.sh {prompt}",
        "bash scripts/agent.sh",
        "bash -x ./scripts/agent.sh",
        "sh -c 'sh scripts/agent.sh'",
    ],
)
def test_a_changed_script_asks_again(proj, script, command):
    e = entry(command)
    config.approve_agent(proj, "mine", e)
    assert config.agent_approved(proj, "mine", e)
    script.write_text("echo two\n", encoding="utf-8")
    assert not config.agent_approved(proj, "mine", e)
    config.approve_agent(proj, "mine", e)
    assert config.agent_approved(proj, "mine", e)


def test_the_question_comes_back_and_the_old_key_is_no_answer(proj, script):
    config.add_agent(proj, "mine", "./scripts/agent.sh", approve=True, by="human:tester")
    assert config.pending_agents(proj) == [] and "mine" in config.agent_entries(proj)
    script.write_text("echo two\n", encoding="utf-8")
    assert "mine" not in config.agent_entries(proj)
    shown = config.pending_agents(proj)[0]["key"]
    script.write_text("echo three\n", encoding="utf-8")
    with pytest.raises(config.Refused, match="changed since you looked"):
        config.allow_agent(proj, "mine", shown, "human:tester")
    config.allow_agent(proj, "mine", config.pending_agents(proj)[0]["key"], "human:tester")
    assert "mine" in config.agent_entries(proj)


@pytest.mark.parametrize(
    "command", ["claude --print", "/usr/bin/env mytool run", "tool notes.md", "tool --log logs/a.log"]
)
def test_a_command_that_runs_no_folder_file_keeps_its_key(proj, command):
    """An update of orch asks nobody again: the key is the one orch always wrote."""
    e = entry(command, interactive="claude", prompt="arg")
    (proj / "notes.md").write_text("x", encoding="utf-8")
    assert config._entry_key(proj, "mine", e) == before(proj, "mine", e)


def test_a_yes_from_before_the_update_stays_and_is_bound_to_the_script_once(proj, script):
    e = entry()
    other = "f" * 64
    keep(before(proj, "mine", e), other)
    assert config.agent_approved(proj, "mine", e)  # the update asks nobody
    assert before(proj, "mine", e) not in kept() and other in kept() and len(kept()) == 2
    assert config.agent_approved(proj, "mine", e)
    script.write_text("echo two\n", encoding="utf-8")
    assert not config.agent_approved(proj, "mine", e)
    assert not config.agent_approved(proj, "mine", e)  # and it is not bound anew


def test_a_script_that_comes_later_asks_too(proj):
    e = entry()
    config.approve_agent(proj, "mine", e)
    assert config.agent_approved(proj, "mine", e)
    (proj / "scripts").mkdir()
    (proj / "scripts" / "agent.sh").write_text("echo\n", encoding="utf-8")
    assert not config.agent_approved(proj, "mine", e)


def test_the_interactive_command_counts_and_files_outside_do_not(proj, script, tmp_path_factory):
    e = entry("claude", interactive="./scripts/agent.sh")
    config.approve_agent(proj, "mine", e)
    script.write_text("echo two\n", encoding="utf-8")
    assert not config.agent_approved(proj, "mine", e)
    out = tmp_path_factory.mktemp("elsewhere") / "agent.sh"
    assert agentscript.named(proj.resolve(), out.as_posix()) == []


@pytest.mark.parametrize(
    "command, files",
    [
        ("tools/agent --x", ["tools/agent"]),
        ("mytool tools/plugin", ["tools/plugin"]),
        ("node tools/agent", ["tools/agent"]),
        ("node -r ./hook.js app", ["hook.js", "app"]),
        ("env -u X ./tools/run", ["tools/run"]),
        ("timeout -s KILL 5 ./tools/run", ["tools/run"]),
        ("sudo python3.12 tools/run", ["tools/run"]),
        ("bash -e run", ["run"]),
        ("bash -e run.txt", ["run.txt"]),
        ("./agent.conf", ["agent.conf"]),
        ("python3 run.py logs/a.log", ["run.py"]),
        ("sh -c ./go.sh;./more", ["go.sh;./more", "go.sh", "more"]),
        ("python3 -um mine", ["mine.py", "mine/__init__.py", "mine"]),
        ("python3 -m mine.agent", ["mine/agent.py", "mine/agent/__init__.py", "mine/agent"]),
        ("tool run --hook=tools/a.py", ["tools/a.py"]),
        ("sh -c './go.sh; ./more'", ["go.sh; ./more", "go.sh", "more"]),
        ("'./my tools/agent.sh' x", ["my tools/agent.sh", "my", "tools/agent.sh"]),
        ("tool --log logs/run.log notes.md --out=logs/x", ["logs/x"]),
        ("../other/agent.sh", []),
    ],
)
def test_which_words_name_a_folder_file(proj, command, files):
    assert [f.replace(os.sep, "/") for f in agentscript.named(proj.resolve(), command)] == files


def test_the_name_is_the_one_the_command_has_whatever_the_system_makes_of_it(proj, monkeypatch):
    """Windows drops a dot at the end of a folder's name when it is asked for a path (relpath asks it)."""
    real = os.path.relpath
    monkeypatch.setattr(os.path, "relpath", lambda *a: real(*a).replace("." + os.sep, os.sep))
    got = agentscript.named(proj.resolve(), "sh -c './go.sh;./more'")
    assert [f.replace(os.sep, "/") for f in got] == ["go.sh;./more", "go.sh", "more"]


def test_a_path_from_the_top_names_a_folder_file_too(proj):
    root = proj.resolve()
    command = f"{root.as_posix()}/tools/agent"
    assert agentscript.named(root, command) == [os.path.join("tools", "agent")]
    assert agentscript.named(root, command, relative=True) == []


def test_a_folder_that_is_run_counts_with_its_start_file(proj):
    (proj / "tools").mkdir()
    start = proj / "tools" / "__main__.py"
    start.write_text("1", encoding="utf-8")
    e = entry("python3 ./tools")
    config.approve_agent(proj, "mine", e)
    start.write_text("2", encoding="utf-8")
    assert not config.agent_approved(proj, "mine", e)


def test_a_script_in_a_folder_with_a_space_counts(proj):
    p = proj / "my tools" / "agent.sh"
    p.parent.mkdir()
    p.write_text("1", encoding="utf-8")
    e = entry(f'"{p.resolve().as_posix()}" {{prompt}}')
    config.approve_agent(proj, "mine", e)
    p.write_text("2", encoding="utf-8")
    assert not config.agent_approved(proj, "mine", e)


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="chmod 000 does not stop this reader")
def test_a_script_nobody_can_read_is_never_a_yes(proj, script):
    config.add_agent(proj, "mine", "./scripts/agent.sh", approve=True, by="human:tester")
    e = config._raw_entries(proj)["mine"]
    script.chmod(0)
    try:
        config.approve_agent(proj, "mine", e)
        assert not config.agent_approved(proj, "mine", e)
        assert not agentscript.same(proj, proj, e)
        assert config.pending_agents(proj)[0]["name"] == "mine"
    finally:
        script.chmod(0o600)


def test_a_module_and_a_name_without_its_ending_count(proj):
    for command, path in (("python3 -m mine", "mine.py"), ("node ./app", "app.js")):
        e = entry(command)
        (proj / path).write_text("1", encoding="utf-8")
        config.approve_agent(proj, "mine", e)
        (proj / path).write_text("2", encoding="utf-8")
        assert not config.agent_approved(proj, "mine", e), command


def test_a_rewrite_that_keeps_size_and_times_is_asked_about_again(proj, script, monkeypatch):
    # Windows: ctime is the creation time, and a rewrite in the same clock tick keeps the write time
    e = entry()
    config.approve_agent(proj, "mine", e)
    assert config.agent_approved(proj, "mine", e)
    kept, real = os.stat(script), os.stat

    def same_stat(path, *a, **k):
        st = real(path, *a, **k)
        return kept if os.path.samestat(st, kept) else st

    monkeypatch.setattr(os, "stat", same_stat)
    old = script.read_bytes()
    script.write_bytes(old[:-1] + bytes([old[-1] ^ 1]))
    assert not config.agent_approved(proj, "mine", e)


def test_an_earlier_yes_that_cannot_be_bound_to_the_script_is_none(proj, script, monkeypatch):
    e = entry()
    keep(before(proj, "mine", e))

    def full(*a, **k):
        raise OSError("no space")

    monkeypatch.setattr(config.procs, "replace", full)
    assert not config.agent_approved(proj, "mine", e)
    monkeypatch.undo()


def test_another_script_in_a_tickets_own_copy_does_not_start(proj, script, tmp_path_factory, monkeypatch):
    from orch import tickets

    config.add_agent(proj, "mine", "./scripts/agent.sh {prompt}", approve=True, by="human:tester")
    copy = tmp_path_factory.mktemp("copy")
    (copy / "scripts").mkdir()
    there = copy / "scripts" / "agent.sh"
    assert config.agent_copy_refused(proj, "mine", proj) is None
    assert config.agent_copy_refused(proj, "mine", copy) is None  # not in the copy: nothing runs
    there.write_bytes(script.read_bytes())
    tid = tickets.create(proj, "Try it", "human:tester")["id"]
    monkeypatch.setattr(runs, "workdir_for", lambda *a: copy)
    assert runs.plan(proj, tid, agent="mine", mode="oneshot")["argv"]
    there.write_text("echo other\n", encoding="utf-8")
    with pytest.raises(config.Refused, match="another one in this ticket's own copy"):
        runs.plan(proj, tid, agent="mine", mode="oneshot")
    script.write_text("echo other\n", encoding="utf-8")  # allowed in the folder, then taken back there
    config.approve_agent(proj, "mine", config._raw_entries(proj)["mine"])
    script.write_text("echo one\n", encoding="utf-8")
    assert config.agent_copy_refused(proj, "mine", copy) is None
