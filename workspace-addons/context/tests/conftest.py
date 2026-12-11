import json
import sys
from pathlib import Path

import pytest

# No test may touch the real ~/.orch-tool (shared helper), and the core (orch) is found by path.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from _orch_test_guard import check_real_home, isolated_orch_home  # noqa: F401

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parents[2] / "workspace" / "src"))
CONTRACTS = HERE.parents[2] / "contracts"


def pytest_sessionfinish(session, exitstatus):
    check_real_home(session)


@pytest.fixture(autouse=True)
def no_outside_env(monkeypatch):
    """The tests run the same inside an agent tool (Claude Code, Copilot ...): core counts a `human:` actor as
    that agent when the tool's variables are set."""
    import os

    from orch import adapters

    for k in set(os.environ) - set(adapters.human_environ(os.environ)):
        monkeypatch.delenv(k)


@pytest.fixture(autouse=True)
def stored_keys(monkeypatch):
    """The key store of a test workspace is refused by the core (test install); tests give the scanner their own."""
    from orch import hider, phone_results

    needles: dict = {}
    monkeypatch.setattr(phone_results, "value_hider", lambda root: hider.Hider(dict(needles)))
    return needles


@pytest.fixture
def ws(tmp_path, monkeypatch):
    from orch import tickets

    root = tmp_path / "Mein Ordner ü"  # spaces and umlauts (R1.6)
    (root / ".orch" / "tickets").mkdir(parents=True)
    monkeypatch.setenv("ORCH_ROOT", str(root))
    monkeypatch.chdir(root)
    root.joinpath(".orch", "test-tickets.json").write_text(
        json.dumps([tickets.create(root, t, "human:severin") for t in ("Theobald escalation", "Offer 2027")]),
        encoding="utf-8",
    )
    return root


@pytest.fixture
def t(ws):
    """The workspace's two tickets as t.t1 and t.t2."""
    from types import SimpleNamespace

    t1, t2 = json.loads((ws / ".orch" / "test-tickets.json").read_text(encoding="utf-8"))
    return SimpleNamespace(t1=t1, t2=t2)


@pytest.fixture
def helper(monkeypatch):
    """Run as a helper: the core sees an agent tool in the environment."""
    monkeypatch.setenv("ORCH_AGENT", "claude")


@pytest.fixture
def cli(ws, capsys):
    from orch_context.cli import main

    def run(*argv):
        code = main([*argv])
        out = capsys.readouterr()
        return code, out.out, out.err

    return run


def jrun(cli, *argv):
    code, out, _ = cli(*argv, "--json")
    return code, json.loads(out)


def validator(schema_path):
    import jsonschema

    schema = json.loads(Path(schema_path).read_text(encoding="utf-8"))
    return jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())
