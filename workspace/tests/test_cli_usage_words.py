"""ORCH-5048: what the command line says for a mistyped command, and for input it cannot read."""

import os

import pytest

from orch import cli


def usage(capsys, *argv):
    """(exit code, stderr) of a command that argparse stops."""
    with pytest.raises(SystemExit) as e:
        cli.main(list(argv))
    return e.value.code, capsys.readouterr().err


@pytest.fixture
def ws(proj, run):
    assert run("init", "--yes", "--no-starter", "--code", "TP")[0] == 0
    assert run("ticket", "new", "First")[0] == 0
    assert run("check", "add", "TP-1", "Step one")[0] == 0
    return proj


@pytest.mark.parametrize("sub", ["kind", "model"])
def test_a_wrong_value_is_not_called_a_command(ws, capsys, sub):
    code, err = usage(capsys, "ticket", sub, "TP-1", "bogus")
    assert code == 2
    assert "command" not in err, err
    assert '"bogus" is not a value' in err and "Choose one of:" in err
    assert ("small_bug" if sub == "kind" else "sonnet") in err  # the values it takes are named


def test_a_wrong_command_is_still_called_a_command(ws, capsys):
    assert usage(capsys, "ticket", "bogus") == (
        2,
        '"bogus" is not an orch ticket command. Run orch ticket --help.\n',
    )
    assert usage(capsys, "bogus")[1] == '"bogus" is not an orch command. Run orch --help.\n'
    assert "is not a ticket status" in usage(capsys, "ticket", "status", "TP-1", "bogus")[1]


@pytest.mark.parametrize(
    ("argv", "flag", "wrong"),
    [
        (("ticket", "new", "Fix", "--due"), "--due", "A ticket needs a title"),
        (("check", "done", "TP-1", "c1", "--note"), "--note", "Say which ticket and task"),
        (("check", "add", "TP-1", "text", "--covers"), "--covers", "A task needs a ticket and text"),
        (("ticket", "show", "TP-1", "--by"), "--by", "Say which ticket"),
    ],
)
def test_the_example_line_is_only_for_missing_arguments(ws, capsys, argv, flag, wrong):
    """The ticket, the task and the title are all there: only the option's value is missing."""
    code, err = usage(capsys, *argv)
    assert code == 2
    assert wrong not in err, err
    assert flag in err and f"Run orch {argv[0]} {argv[1]} --help." in err


def test_the_example_line_still_shows_for_missing_arguments(ws, capsys):
    assert usage(capsys, "ticket", "show")[1].startswith("Say which ticket, for example:")
    assert usage(capsys, "check", "add")[1].startswith("A task needs a ticket and text")
    assert usage(capsys, "check", "done", "TP-1")[1].startswith("Say which ticket and task")
    assert usage(capsys, "ticket", "new")[1].startswith("A ticket needs a title")


@pytest.mark.parametrize(
    ("argv", "extra", "leaf"),
    [
        (("ticket", "show", "TP-1", "extra"), "extra", "orch ticket show"),
        (("ticket", "new", "Fix", "the", "login"), "the login", "orch ticket new"),
        (("tokens", "extra"), "extra", "orch tokens"),
    ],
)
def test_an_extra_word_names_the_help_of_the_command_itself(ws, capsys, argv, extra, leaf):
    code, err = usage(capsys, *argv)
    assert code == 2
    assert err == f"unrecognized arguments: {extra}. Run {leaf} --help.\n"


LONG = "token " + "ä" * 300  # a text given where a file is expected: longer than any file name


@pytest.mark.parametrize(
    "argv",
    [("secret", "scan", LONG), ("inbox", "drop", LONG), ("skill", "check", "--path", LONG)],
)
def test_a_text_where_a_file_is_expected_is_refused_in_plain_words(ws, run, argv):
    code, out, err = run(*argv)  # on develop: OSError (File name too long), a traceback
    assert code == 2 and err.startswith("Refused: "), err
    assert "Traceback" not in err and "Errno" not in err


@pytest.mark.skipif(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), reason="needs chmod")
def test_inbox_drop_of_a_file_that_cannot_be_read_is_refused(ws, run, tmp_path):
    f = tmp_path / "locked.txt"
    f.write_text("hello")
    f.chmod(0)
    try:
        code, _, err = run("inbox", "drop", str(f))
    finally:
        f.chmod(0o600)
    assert code == 2 and err.startswith("Refused: ") and "locked.txt" in err


@pytest.mark.parametrize("line", ['workspace = "My work"\n', "workspace = 5\n", "agents = 5\n"])
@pytest.mark.parametrize("argv", [("ticket", "new", "T"), ("agents",), ("init", "--yes"), ("doctor",)])
def test_a_section_written_as_a_key_is_refused_in_plain_words(ws, run, line, argv):
    """A hand edit that writes a section name as a key: every command says which line to fix, none crashes."""
    cfg = ws / ".orch" / "config.toml"
    cfg.write_text(line, encoding="utf-8")
    code, out, err = run(*argv)  # on develop: AttributeError ('str' object has no attribute 'get')
    name = line.split(" ")[0]
    if argv == ("doctor",):  # the health check does not refuse: it names the problem (ORCH-5110)
        assert code == 0, err
        assert "problem" in out and f"[{name}]" in out and "config.toml" in out, out
    else:
        assert code == 2 and err.startswith("Refused: "), err
        assert f"[{name}]" in err and "config.toml" in err
    assert cfg.read_text(encoding="utf-8") == line  # the person's file is never rewritten


@pytest.mark.parametrize("line", ['workspace = "My work"\n', "agents = 5\n"])
def test_status_still_answers_with_such_a_settings_file(ws, run, line):
    """orch status lists every workspace of this computer: one broken settings file never ends it."""
    (ws / ".orch" / "config.toml").write_text(line, encoding="utf-8")
    code, out, err = run("status")  # on develop `agents = 5`: AttributeError
    assert "Traceback" not in err and code in (0, 2)
    assert code == 0 or err.startswith("Refused: ")


def test_a_settings_file_with_real_sections_still_reads(ws, run):
    (ws / ".orch" / "config.toml").write_text('[workspace]\ncode = "TP"\n\n[agents]\n', encoding="utf-8")
    assert run("ticket", "list")[0] == 0


def test_a_word_where_a_number_belongs_is_said_in_plain_words(ws, capsys):
    """ORCH-6531: it said "argument pr: invalid int value: 'abc'"."""
    code, err = usage(capsys, "review", "security", "abc", "ok", "fine")
    assert code == 2
    assert err == '"abc" is not a whole number. Run orch review security --help.\n'
    err = usage(capsys, "ticket", "patch", "TP-1", "{}", "--if-revision", "it's")[1]
    assert err == '"it\'s" is not a whole number for --if-revision. Run orch ticket patch --help.\n'


def test_a_call_file_that_is_not_there_is_said_in_plain_words(ws, run):
    """ORCH-6531: it said "[Errno 2] No such file or directory"."""
    code, _out, err = run("chat", "points", "no-such.json")
    assert code == 2 and "Errno" not in err
    assert "There is no file no-such.json." in err
    (ws / "bad.json").write_text("not json", encoding="utf-8")
    err = run("chat", "points", "bad.json")[2]
    assert "bad.json is not valid JSON" in err


def test_the_daily_card_names_its_next_step_once(ws, run):
    """ORCH-6531: the last line of `orch chat daily` stood there twice."""
    assert run("inbox", "drop", "--text", "Call the caterer")[0] == 0
    out = run("chat", "daily")[1]
    assert out.count("Next: ") == 1 and "orch chat sorted" in out


@pytest.mark.parametrize(
    "argv", [("secret", "scan"), ("secret", "add", "mailkey", "--type", "token", "--by", "human:owner")]
)
def test_a_command_that_waits_for_typed_text_says_so(ws, run, monkeypatch, argv):
    """ORCH-6531: at a terminal both stood still without a word."""
    import io
    import sys

    from orch import term

    class Typed(io.TextIOWrapper):
        pass

    monkeypatch.setattr(sys, "stdin", Typed(io.BytesIO(b"nothing special\n"), encoding="utf-8"))
    monkeypatch.setattr(term, "is_terminal", lambda stream: stream is sys.stdin)
    end = "Ctrl-Z and Enter" if sys.platform == "win32" else "Ctrl-D"
    assert f"then press Enter and {end}" in run(*argv)[2]
    monkeypatch.setattr(sys, "stdin", Typed(io.BytesIO(b"nothing special\n"), encoding="utf-8"))
    monkeypatch.setattr(term, "is_terminal", lambda stream: False)
    assert "then press Enter" not in run(*argv)[2]
