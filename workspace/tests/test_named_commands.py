"""ORCH-4855: a command orch names in a refusal, a next line or a docs page is one its real parser takes.

The commands are read from what orch says, their <placeholders> are filled in, and the parser of the command
gets them (the add-ons' own places are tested in their packages)."""

import json
import re
import shlex
from pathlib import Path

import pytest

from orch import cli, health, keystore, mcpoauth, nextstep, renew, tickets
from orch.errors import Refused

ROOT = Path(__file__).resolve().parents[2]


def _parse(said: str) -> list:
    """Every command in the words (at their start or after a colon), parsed; a refused one fails the test."""
    parser = cli.build_parser(show_all=True)
    found = re.findall(r"(?:^|: )(orch [a-z][^`()]*)", said)
    assert found, said
    out = []
    for command in found:
        argv = shlex.split(re.sub(r"<[^>]+>", "x", command))[1:]
        try:
            out.append(parser.parse_args(argv))
        except SystemExit:
            pytest.fail(f"orch names a command it refuses: {command}")
    return out


def _card(proj, run, new_ticket):
    tid = new_ticket("Files")
    code, out, err = run("ask", tid, "Turn it on?", "--run", "orch logins status", "--by", "agent:helper")
    assert code == 0, out + err
    return tid


def test_the_refusal_of_a_card_answered_by_a_helper(proj, run, new_ticket):
    tid = _card(proj, run, new_ticket)
    with pytest.raises(Refused, match="waits for the owner") as e:
        tickets.answer(proj, tickets.load(proj, tid)["id"], "q1", "yes", "agent:helper", "cli")
    assert [a.cmd for a in _parse(str(e.value))] == ["review"]
    entry = tickets.load(proj, tid)["questions"][0]
    said = [x for x in _strings("tickets.py") if x.startswith("This card waits for the owner")]
    assert entry["answer"] is None and len(said) == 2 and set(said) == {str(e.value)}


def _strings(name: str) -> list[str]:
    import ast

    tree = ast.parse((ROOT / "workspace/src/orch" / name).read_text(encoding="utf-8"))
    return [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def test_the_refusal_without_the_sign_in_client_key(proj):
    with pytest.raises(Refused, match="no orch key named docs-client") as e:
        mcpoauth.given_client(proj, "docs-client")
    (args,) = _parse(str(e.value))
    assert (args.name, args.type) == ("docs-client", "json")


def test_the_refusal_to_replace_a_key_that_is_a_file(proj, monkeypatch):
    monkeypatch.setattr(renew, "person_only", lambda root, by: None)
    monkeypatch.setattr(health, "workspace_recipes", lambda root: [{"name": "deploy", "key": "deploy-key"}])
    monkeypatch.setattr(keystore, "list_keys", lambda root: [{"name": "deploy-key", "type": "key-file"}])
    with pytest.raises(Refused, match="This key is a file") as e:
        renew.replace_key(proj, "deploy", "x")
    (args,) = _parse(str(e.value))
    assert (args.name, args.type, str(args.file)) == ("deploy-key", "key-file", "x")


def test_the_next_line_after_the_webhook_list():
    (args,) = _parse(nextstep.hint("relay webhook list", [], None))
    assert args.once and args.ticket == "x"


def test_the_focus_page_in_the_shipped_docs_names_the_add_ons_commands():
    """The copy orch ships (shipped_addons.json) is generated from the add-on's docs.json."""
    text = json.dumps(
        json.loads((ROOT / "workspace/src/orch/shipped_addons.json").read_text(encoding="utf-8"))
    )
    assert set(re.findall(r"orch focus ([a-z]+)", text)) <= {"open", "needs", "setup"}
