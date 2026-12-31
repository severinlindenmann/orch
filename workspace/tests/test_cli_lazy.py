"""ORCH-2929: an `orch` command imports only the modules it runs (R8.3: local CLI under 300 ms; a 2-core
Windows laptop paid ~480 ms for 351 modules on every command). Two parts: the tables in cli.py that route a
command to its own module stay true, and a regression check on what `import orch.cli` and an everyday command
load."""

import argparse
import importlib
import json
import subprocess
import sys

import pytest

from orch import addons, cli

# The import budget: what is loaded now plus room to grow. A command that suddenly needs far more (a top-level
# import of the relay, publish, crypto or a web server) fails here; raise a number only with a reason.
IMPORT_BUDGET = 8  # orch modules really loaded by `import orch.cli` (today 4)
COMMAND_BUDGET = {  # orch modules really loaded by the whole command (today 18 / 39 / 33 / 40)
    ("--version",): 30,
    (
        "ticket",
        "list",
        "--json",
    ): 62,  # ORCH-4379: orch.runtoken runs before every command (small, no heavy import)
    ("ticket", "show", "1"): 55,
    ("check", "add", "1", "x"): 61,  # ORCH-6741: orch.plainargs (cli's own parser code, shared with add-ons)
}
# Never loaded by an everyday local command: the relay and publish clients, crypto, web servers
HEAVY = (
    *("cryptography", "jsonschema", "http.server"),
    *("orch.publish", "orch.relay", "orch.cli_clients", "orch.chat"),
)


def _full_tree() -> dict:
    return cli.build_parser(show_all=True)._subparsers._group_actions[0].choices


def _commands_of(build: str) -> set[str]:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd")
    cli._builder(build)(sub, argparse.ArgumentParser(add_help=False))
    return set(sub.choices)


def test_owner_table_names_every_command_of_the_full_tree():
    assert set(cli._OWNER) == set(_full_tree())
    assert set(cli._OWNER.values()) <= set(cli._PARSERS)


@pytest.mark.parametrize("build", cli._PARSERS)
def test_each_builder_adds_exactly_the_commands_it_owns(build):
    assert _commands_of(build) == {c for c, b in cli._OWNER.items() if b == build}


def test_full_tree_keeps_the_help_order_of_the_builders():
    order = [c for b in cli._PARSERS for c in sorted(_commands_of(b))]
    assert sorted(_full_tree()) == sorted(order)
    seen = list(_full_tree())
    firsts = [seen.index(c) for b in cli._PARSERS for c in sorted(_commands_of(b))[:1]]
    assert firsts == sorted(firsts)  # builder by builder, as `orch --help-all` always listed them


class _Strict(argparse.Namespace):
    def __getattr__(self, name):  # a dispatch that is not this command's reads nothing beyond cmd
        raise AssertionError(f"read args.{name}")


@pytest.mark.parametrize("name", sorted({b for b in cli._OWNER.values() if not b.startswith("_")}))
def test_a_module_dispatch_claims_only_its_own_commands(name):
    """run() calls only the owner's dispatch; this proves no other module would have claimed the command."""
    if not hasattr(importlib.import_module(f"orch.{name}"), "dispatch"):
        pytest.skip("no dispatch")
    mod = importlib.import_module(f"orch.{name}")
    for cmd, owner in cli._OWNER.items():
        if owner != name:
            ns = _Strict()
            ns.cmd = cmd
            assert mod.dispatch(ns, None) is False, (name, cmd)


def test_built_in_add_ons_are_the_only_commands_that_need_the_add_on_check():
    assert {c for c in cli._OWNER if not cli._core_only(c)} == set(addons.CORE_ADDONS)
    assert not cli._core_only("some-add-on")  # unknown: the add-on check runs, as before


def test_a_branch_parser_parses_like_the_full_tree():
    for argv in (["ticket", "list", "--json"], ["check", "add", "t_abcdef", "x"], ["needs", "--json"]):
        branch = cli.build_parser(command=argv[0]).parse_args(argv)
        full = cli.build_parser().parse_args(argv)
        assert vars(branch) == vars(full)


_PROBE = """
import contextlib, io, json, sys
before = set(sys.modules)
from orch.cli import main
def loaded():
    return sorted(m for m in set(sys.modules) - before if type(sys.modules[m]).__name__ != "_LazyModule")
at_import = loaded()
if sys.argv[1:]:
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        try:
            main(sys.argv[1:])
        except SystemExit:
            pass
print(json.dumps({"import": at_import, "command": loaded()}))
"""


def _probe(cwd, *argv) -> dict:
    r = subprocess.run(
        [sys.executable, "-c", _PROBE, *argv], capture_output=True, text=True, cwd=cwd, timeout=120
    )
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def _orch(mods):
    return [m for m in mods if m == "orch" or m.startswith("orch.")]


def _heavy(mods):
    return [m for m in mods if any(m == h or m.startswith(h + ".") for h in HEAVY)]


def test_import_orch_cli_loads_almost_nothing(tmp_path):
    got = _probe(tmp_path)["import"]
    assert len(_orch(got)) <= IMPORT_BUDGET, _orch(got)
    assert not _heavy(got), _heavy(got)


def test_everyday_commands_stay_inside_their_import_budget(proj, run, subprocess_home):
    run("init")
    run("ticket", "new", "Probe")
    run("check", "add", "1", "first")
    for argv, budget in COMMAND_BUDGET.items():
        got = _probe(proj, *argv)["command"]
        assert len(_orch(got)) <= budget, (argv, len(_orch(got)), _orch(got))
        assert not _heavy(got), (argv, _heavy(got))
