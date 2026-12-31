"""ORCH-6741: a wrong or missing word is answered in plain words, by orch and by every add-on."""

import re
from pathlib import Path

import pytest

from orch import cli
from orch.plainargs import PlainParser

ADDONS = Path(__file__).resolve().parents[2] / "workspace-addons"


def parser():
    p = PlainParser(prog="orch demo")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("search")
    s.add_argument("words", nargs="+")
    s.add_argument("--kind", choices=["a", "b"])
    s.add_argument("--limit", type=int)
    return p


@pytest.mark.parametrize(
    "argv, said",
    [
        (["gibtesnicht"], '"gibtesnicht" is not an orch demo command. Run orch demo --help.'),
        ([], "Say what to do: orch demo <command>, one of: search."),
        (["search"], "Missing words. Usage: orch demo search"),
        (["search", "x", "--kind", "z"], '"z" is not a value for --kind. Choose one of: a, b.'),
        (["search", "x", "--limit", "many"], '"many" is not a whole number for --limit.'),
        (["search", "x", "--nope"], "unrecognized arguments: --nope. Run orch demo search --help."),
    ],
)
def test_words(argv, said, capsys):
    with pytest.raises(SystemExit) as e:
        parser().parse_args(argv)
    err = capsys.readouterr().err
    assert e.value.code == 2
    assert said in err and "error:" not in err and "invalid choice" not in err


def test_no_add_on_command_line_uses_argparse_errors():
    """A top parser (it has `prog=`) of an add-on is a PlainParser, or a class of its own that words errors.
    The share server is a program orch starts, never one a person types."""
    bare = [
        str(f.relative_to(ADDONS))
        for f in ADDONS.glob("*/src/**/*.py")
        if f.name != "share_server.py"
        and re.search(r"argparse\.ArgumentParser\(\s*(prog|description)=", f.read_text(encoding="utf-8"))
        and "parents=[" not in f.read_text(encoding="utf-8")
    ]
    assert bare == []


@pytest.mark.parametrize(
    "words, commands",
    [
        (("secret",), ("env", "file", "exec", "list", "get", "add", "remove", "profile", "scan")),
        (("job",), ("start", "step", "progress", "end", "done", "fail", "list", "show")),
        (("record",), ("tail", "query", "counts", "settings", "delete-detail", "hook")),
        (("conn",), ("list", "show", "allow")),
        (("logins",), ("renew", "replace", "add", "remove")),
    ],
)
def test_help_names_each_command_with_a_line(words, commands, capsys):
    """ORCH-6741: these groups stay out of `orch --help`, their own --help lists what they can do."""
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args([*words, "--help"])
    out = capsys.readouterr().out
    for name in commands:
        assert re.search(rf"^\s+{name}(\s|$)", out, re.M), (name, out)
