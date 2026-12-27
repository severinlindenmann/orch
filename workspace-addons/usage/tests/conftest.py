import json
import os
import sys
import textwrap
from datetime import UTC, datetime
from pathlib import Path

import pytest

# No test may touch the real ~/.orch-tool (shared helper), and the core (orch) is found by path.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from _orch_test_guard import check_real_home, isolated_orch_home  # noqa: F401

HERE = Path(__file__).parent
CORE_SRC = str(HERE.parents[2] / "workspace" / "src")
sys.path.insert(0, CORE_SRC)
# a started `python -m orch_usage` finds it the same way (orch.runfiles, ORCH-4756)
os.environ["PYTHONPATH"] = os.pathsep.join(p for p in (CORE_SRC, os.environ.get("PYTHONPATH")) if p)
# imported now, so isolated_orch_home fakes its real home: Usage keeps its files in the test's tool home (ORCH-943)
import orch.addons  # noqa: F401


def pytest_sessionfinish(session, exitstatus):
    check_real_home(session)


def switcher_data(active=1, first=(97.0, 80.0), second=(0.0, 78.0), third=(23.0, 44.0), back=None):
    """What `cswap list --json` answers, with made-up addresses (never real ones). back: when every window starts
    again; without it fixed times that are over by now."""

    def acct(n, addr, org, is_org, h, w):
        return {
            "number": n,
            "email": addr,
            "organizationName": org,
            "organizationUuid": f"0000000{n}-0000-0000-0000-000000000000",
            "isOrganization": is_org,
            "active": n == active,
            "usageStatus": "ok",
            "usage": {
                "fiveHour": {"pct": h, "resetsAt": back or "2026-11-16T19:29:59.99+00:00"},
                "sevenDay": {
                    "pct": w,
                    "resetsAt": back or "2026-11-18T19:59:59.99+00:00",
                    "willLastToReset": False,
                },
            },
            "threshold": 99.9,
            "loginExpiresAt": "2026-11-17T21:03:10Z",
            # now: numbers the switcher fetched long ago are not used (switching.STALE_MINUTES, ORCH-3870)
            "usageFetchedAt": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }

    return {
        "schemaVersion": 1,
        "activeAccountNumber": active,
        "accounts": [
            acct(1, "first@example.test", "first@example.test's Organization", True, *first),
            acct(2, "second@example.test", "second@example.test's Organization", True, *second),
            acct(3, "third@example.test", "TEAMCO", True, *third),
        ],
    }


@pytest.fixture
def fake_switcher(tmp_path, monkeypatch):
    """A fake `cswap`: answers `list --json` from a file and refuses everything else (no switch in a test)."""
    if os.name == "nt":
        pytest.skip("shell script stub")
    d = tmp_path / "bin"
    d.mkdir()
    answer = tmp_path / "switcher.json"
    calls = tmp_path / "switcher-calls.txt"
    answer.write_text(json.dumps(switcher_data()), encoding="utf-8")
    exe = d / "cswap"
    exe.write_text(
        textwrap.dedent(f"""\
            #!{sys.executable}
            import sys
            open({str(calls)!r}, "a").write(" ".join(sys.argv[1:]) + "\\n")
            if sys.argv[1:] == ["list", "--json"]:
                sys.stdout.write(open({str(answer)!r}).read())
                sys.exit(0)
            sys.exit(3)
            """),
        encoding="utf-8",
    )
    exe.chmod(0o755)
    monkeypatch.setenv("ORCH_USAGE_SWITCHER", str(exe))

    class Fake:
        path = exe

        @staticmethod
        def answer(data):
            answer.write_text(json.dumps(data) if not isinstance(data, str) else data, encoding="utf-8")

        @staticmethod
        def calls():
            return calls.read_text(encoding="utf-8").splitlines() if calls.exists() else []

    return Fake


@pytest.fixture
def no_switcher(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCH_USAGE_SWITCHER", str(tmp_path / "missing-cswap"))


@pytest.fixture
def ws(tmp_path, monkeypatch):
    root = tmp_path / "ws"
    (root / ".orch" / "tickets").mkdir(parents=True)
    monkeypatch.setenv("ORCH_ROOT", str(root))
    # a helper's own session (CLAUDECODE ...) must not make the test's person an agent (ORCH-5038)
    for k in ("ORCH_RUN", "ORCH_AGENT", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"):
        monkeypatch.delenv(k, raising=False)
    return root


@pytest.fixture
def cli(ws, capsys):
    from orch_usage.cli import main

    def run(*argv):
        code = main([*argv])
        out = capsys.readouterr()
        return code, out.out, out.err

    return run


def jrun(cli, *argv):
    code, out, _ = cli(*argv, "--json")
    return code, json.loads(out)


@pytest.fixture
def switcher(tmp_path, monkeypatch):
    """A fake `cswap` that lists from a file and really moves `active` on `switch N` (and logs every call)."""
    d = tmp_path / "bin"
    d.mkdir()
    answer = tmp_path / "switcher.json"
    calls = tmp_path / "switcher-calls.txt"
    fail = tmp_path / "switcher-fails"
    answer.write_text(json.dumps(switcher_data()), encoding="utf-8")
    exe = d / "cswap"
    exe.write_text(
        textwrap.dedent(f"""\
            #!{sys.executable}
            import json, os, sys
            a = sys.argv[1:]
            open({str(calls)!r}, "a").write(" ".join(a) + "\\n")
            if a == ["list", "--json"]:
                sys.stdout.write(open({str(answer)!r}).read()); sys.exit(0)
            if len(a) == 2 and a[0] in ("enable", "switch"):
                if os.path.exists({str(fail)!r}):
                    sys.exit(1)
                if a[0] == "switch":
                    d = json.load(open({str(answer)!r}))
                    n = int(a[1])
                    d["activeAccountNumber"] = n
                    for x in d["accounts"]:
                        x["active"] = x["number"] == n
                    json.dump(d, open({str(answer)!r}, "w"))
                sys.exit(0)
            sys.exit(3)
            """),
        encoding="utf-8",
    )
    exe.chmod(0o755)
    monkeypatch.setenv("ORCH_USAGE_SWITCHER", str(exe))

    class Fake:
        @staticmethod
        def use(active=None, **acc):
            """Set use per account: first=(5h, week), second=..., third=...; keeps the active one unless given."""
            cur = json.loads(answer.read_text())
            act = active if active is not None else cur["activeAccountNumber"]
            data = switcher_data(active=act, **acc)
            answer.write_text(json.dumps(data), encoding="utf-8")

        @staticmethod
        def no_accounts():
            data = {"schemaVersion": 1, "activeAccountNumber": None, "accounts": []}
            answer.write_text(json.dumps(data), encoding="utf-8")

        @staticmethod
        def reset_5h(n, at="2026-11-16T23:00:00+00:00"):
            cur = json.loads(answer.read_text())
            for x in cur["accounts"]:
                if x["number"] == n:
                    x["usage"]["fiveHour"]["resetsAt"] = at
            answer.write_text(json.dumps(cur), encoding="utf-8")

        @staticmethod
        def active():
            return json.loads(answer.read_text())["activeAccountNumber"]

        @staticmethod
        def calls():
            return calls.read_text().splitlines() if calls.exists() else []

        @staticmethod
        def changes():  # a read and the question what `run` can do (route.probe) change nothing
            return [c for c in Fake.calls() if not c.startswith("list") and c != "run --help"]

        @staticmethod
        def failing(on=True):
            fail.write_text("x") if on else fail.unlink(missing_ok=True)

    return Fake
