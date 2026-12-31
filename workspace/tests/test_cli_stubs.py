"""Reserved commands refuse, with no side effects."""

import pytest

from orch import cli

PAIRS = [  # `record delete-detail` is built (test_insights_settings.py)
    ("job", "run"),
    ("conn", "list"),
    ("conn", "show"),
    ("conn", "allow"),
    ("run", "type"),
]


@pytest.mark.parametrize("group,sub", PAIRS)
def test_stubs(proj, capsys, group, sub):
    before = sorted(proj.rglob("*"))
    assert cli.main([group, sub, "value"]) == 2
    assert "not built yet" in capsys.readouterr().err
    assert sorted(proj.rglob("*")) == before


@pytest.mark.parametrize("flag", ["--help", "--help-all"])
def test_hidden(proj, capsys, flag):
    with pytest.raises(SystemExit) as exc:
        cli.main([flag])
    assert exc.value.code == 0
    words = capsys.readouterr().out.split()
    assert not set(words) & {"secret", "record", "job", "conn"}


@pytest.mark.parametrize("group", ["record", "job", "conn"])
def test_no_subcommand_lists_what_is_built(proj, capsys, group):
    """ORCH-6599: `orch job` named `run`, `orch conn` its three words: a person tried them and got nothing."""
    assert cli.main([group]) == 2
    err = capsys.readouterr().err
    assert "None" not in err and ("not built yet" in err if group == "conn" else "Subcommands:" in err)
    assert "run." not in err and "allow" not in err


def test_a_refusal_that_names_no_command_says_where_to_read_more(proj, capsys):
    """ORCH-6599 (R8.4): about 56 refusals said what is wrong and stopped there."""
    from orch import nextstep

    parser = cli.build_parser(False, None, frozenset())
    args = parser.parse_args(["job", "show", "j_x"])
    assert nextstep.more(parser, args, "There is no such job.") == "More: orch job show --help"
    assert nextstep.more(parser, args, "Try: orch job list") is None
    assert cli.main(["job", "show", "j_abcdef"]) == 2
    assert capsys.readouterr().err.splitlines()[-1] == "More: orch job show --help"
    assert cli.main(["conn", "list"]) == 2  # its own next step: no second line
    assert "More:" not in capsys.readouterr().err
