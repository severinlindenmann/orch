"""ORCH-3417: the ticket's Keys row says whether a kept key was used. keepkey.last_uses reads the ticket's
run record: the newest key.use of that key that was not refused, or None (not used yet)."""

import io
import json
import os
import sys

import pytest

from orch import cli, keepkey

SECRET = "Qz7Xp2mK9-vL4zR8sT-Wn5d"  # made-up value, long enough to be stored
NOTE = f"Send one test order to https://shop.example.com/hook?token={SECRET}"
RUN = "r_8k2m02"


@pytest.fixture
def ws(proj, monkeypatch):
    from orch import addons

    base = addons.real_home() / ".orch-test"
    root = base / "ws"
    (root / ".orch" / "tickets").mkdir(parents=True)
    (base / "home").mkdir()
    monkeypatch.setenv("ORCH_HOME", str(base / "home"))
    monkeypatch.chdir(root)
    return root


@pytest.fixture
def run(capsys, monkeypatch):
    def _run(*argv):
        monkeypatch.setattr("sys.stdin", io.StringIO(""))
        try:
            code = cli.main(list(argv))
        except SystemExit as e:
            code = e.code
        cap = capsys.readouterr()
        return code, cap.out, cap.err

    return _run


def _kept(run) -> str:
    code, out, err = run(
        "ticket", "new", "Test the hook", "--note", NOTE, "--keep-key", "shop-hook", "--json"
    )
    assert code == 0, out + err
    return json.loads(out)["id"]


def _in_run(ws, monkeypatch, tid):
    from orch import runs

    runs._write(ws, {"run": RUN, "ticket": tid, "pid": os.getpid()})
    monkeypatch.setenv("ORCH_RUN", RUN)
    monkeypatch.setenv("ORCH_TICKET", tid)


def test_not_used_yet(ws, run):
    tid = _kept(run)
    assert keepkey.last_uses(ws, tid, ["shop-hook"]) == {"shop-hook": None}


def test_a_use_in_the_tickets_run_counts(ws, run, monkeypatch):
    tid = _kept(run)
    _in_run(ws, monkeypatch, tid)
    code, out, err = run(
        "secret", "env", "--by", "agent:test", "shop-hook", "--",
        sys.executable, "-c", "import os; assert os.environ['SHOP_HOOK']",
    )  # fmt: skip
    assert code == 0, out + err
    got = keepkey.last_uses(ws, tid, ["shop-hook", "other"])
    assert got["other"] is None and isinstance(got["shop-hook"], str) and got["shop-hook"].endswith("Z")
    assert keepkey.last_uses(ws, "t_zzzzzz", ["shop-hook"]) == {"shop-hook": None}  # another ticket's run


def test_a_refused_use_is_no_use(monkeypatch):
    from orch import reads

    rows = [  # newest first, as the record query answers
        {"at": "2026-12-08T10:00:00Z", "used": {"name": "shop-hook"}, "data": {"refused": "get_off"}},
        {"at": "2026-12-08T09:00:00Z", "used": {"name": "x"}, "data": {"profile": "shop-hook"}},
        {"at": "2026-12-08T08:00:00Z", "used": {"name": "shop-hook"}, "data": {}},
        {"at": "2026-12-08T07:00:00Z", "used": {"name": "only-refused"}, "data": {"refused": "no_run"}},
    ]
    seen = []
    monkeypatch.setattr(reads, "record_query", lambda root, argv: seen.append(argv) or {"items": rows})
    got = keepkey.last_uses("ws", "t_abcdef", ["shop-hook", "only-refused"])
    assert got == {"shop-hook": "2026-12-08T09:00:00Z", "only-refused": None}
    assert seen[0][-6:] == ["--ticket", "t_abcdef", "--kind", "key.use", "--limit", "500"]


def test_older_pages_are_read_until_every_key_is_found(monkeypatch):
    from orch import reads

    pages = {
        None: {"items": [{"at": "2026-12-08T10:00:00Z", "used": {"name": "busy"}, "data": {}}], "next": "c1"},
        "c1": {
            "items": [{"at": "2026-12-01T10:00:00Z", "used": {"name": "quiet"}, "data": {}}],
            "next": "c2",
        },
        "c2": {
            "items": [{"at": "2026-11-01T10:00:00Z", "used": {"name": "quiet"}, "data": {}}],
            "next": None,
        },
    }
    asked = []

    def query(root, argv):
        after = argv[argv.index("--after") + 1] if "--after" in argv else None
        asked.append(after)
        return pages[after]

    monkeypatch.setattr(reads, "record_query", query)
    got = keepkey.last_uses("ws", "t_abcdef", ["busy", "quiet"])
    assert got == {"busy": "2026-12-08T10:00:00Z", "quiet": "2026-12-01T10:00:00Z"} and asked == [None, "c1"]


def test_a_damaged_line_is_skipped(monkeypatch):
    from orch import reads

    rows = ["x", {"at": "t", "used": {"name": ["a"]}, "data": {"profile": {"b": 1}}}, {"at": 5, "used": {}}]
    monkeypatch.setattr(reads, "record_query", lambda root, argv: {"items": rows})
    assert keepkey.last_uses("ws", "t_abcdef", ["k"]) == {"k": None}


def test_a_record_that_cannot_be_read_says_not_used(ws, monkeypatch):
    from orch import reads

    def broken(*a, **k):
        raise OSError("gone")

    monkeypatch.setattr(reads, "record_query", broken)
    assert keepkey.last_uses(ws, "t_abcdef", ["k"]) == {"k": None}
