"""ORCH-4855: a command orch names in a refusal, a next line or a docs page is one its real parser takes.

The commands are read from what orch says, their <placeholders> are filled in, and the parser of the command
gets them (the add-ons' own places are tested in their packages)."""

import argparse
import importlib
import importlib.util
import json
import re
import shlex
import sys
import tomllib
import types
from pathlib import Path

import pytest

from orch import addons as addons_mod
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
    said = [x for x in _strings("tickets_questions.py") if x.startswith("This card waits for the owner")]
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


class _Caught(Exception):
    pass


def _addon_parser(name: str, monkeypatch) -> argparse.ArgumentParser | None:
    """The parser an add-on's own program builds, caught before it reads anything; None without one."""
    src = ROOT / "workspace-addons" / name / "src"
    monkeypatch.syspath_prepend(str(src))
    # croniter is automation's own dependency; only its parser is read here
    if "croniter" not in sys.modules and not importlib.util.find_spec("croniter"):
        stub = types.ModuleType("croniter")
        stub.__getattr__ = lambda name: Exception
        monkeypatch.setitem(sys.modules, "croniter", stub)
    (manifest,) = src.glob("*/orch-addon.toml")  # the package's name is not always the add-on's (network-reach)
    module = importlib.import_module(f"{tomllib.loads(manifest.read_text(encoding='utf-8'))['run']}.cli")

    def catch(self, *a, **k):
        raise _Caught(self)

    with monkeypatch.context() as m:
        m.setattr(argparse.ArgumentParser, "parse_args", catch)
        m.setattr(argparse.ArgumentParser, "parse_known_args", catch)
        try:
            module.main(["list"])
        except _Caught as e:
            return e.args[0]
    return None


def _subcommands(parser) -> dict:
    return next((a.choices for a in parser._actions if isinstance(a, argparse._SubParsersAction)), {})


DATED = {"decisions.md", "local-only-plan.md", "owner-decisions.md", "owner-plan.md"}  # history and plans
NOT_FOR_TYPING = {
    "dashboard.md: orch dashboard token",  # named as retired
    "write-an-addon.md: orch opening-hours status",  # the made-up add-on of the how-to
}


def test_the_commands_in_the_readme_and_the_docs_exist(monkeypatch):
    """Command and subcommand words only: a docs line may leave out the arguments."""
    monkeypatch.syspath_prepend(str(ROOT / "workspace-addons/browse/src"))
    from orch_browse.cli import BROWSER_CMDS  # browse reads its words itself

    core = _subcommands(cli.build_parser(show_all=True))
    addon_names = {p.name for p in (ROOT / "workspace-addons").iterdir() if (p / "src").is_dir()}
    addons = {}
    unknown = []
    for doc in [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]:
        if doc.name in DATED:
            continue
        for said in re.findall(r"`orch ([^`]+)`", doc.read_text(encoding="utf-8")):
            first, *rest = said.split()
            if not re.fullmatch(r"[a-z][a-z-]*", first):
                continue  # `orch --help`, `orch <name>`, `orch automation|dashboard`
            if first in addon_names and first != "browse":
                if first not in addons:
                    addons[first] = _addon_parser(first, monkeypatch)
                parser = addons[first]
                assert parser, f"no parser caught for the add-on {first}: its docs lines went unchecked"
                choices = _subcommands(parser)
            elif first == "browse":
                choices = dict.fromkeys([*BROWSER_CMDS, "setup", "view"])
            elif first in core:
                choices = _subcommands(core[first])
            else:
                unknown.append(f"{doc.name}: orch {said}")
                continue
            if choices and rest and re.fullmatch(r"[a-z][a-z-]*", rest[0]) and rest[0] not in choices:
                unknown.append(f"{doc.name}: orch {said}")
    assert not set(unknown) - NOT_FOR_TYPING, "\n".join(unknown)


def test_turning_on_an_add_on_by_the_name_its_page_shows(proj):
    for project_only in (False, True):
        with pytest.raises(Refused, match="is named focus") as e:
            addons_mod.add(proj, "live", project_only=project_only)
        (args,) = _parse(str(e.value))
        assert args.names == ["focus"]


def test_the_next_line_of_a_ticket_that_waits_for_its_sub_tickets(proj, run, new_ticket):
    parent = new_ticket("Big")
    run("ticket", "new", "Part", "--parent", parent)
    code, out, err = run("ticket", "status", parent, "review", "--by", "agent:helper")
    assert code == 0 and "Waiting, not Review" in out, out + err
    (args,) = _parse(out.split("Next:")[1].strip())
    assert (args.cmd, args.sub) == ("ticket", "tree")
