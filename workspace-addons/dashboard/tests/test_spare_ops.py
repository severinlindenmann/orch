"""Settings > Spare computers (ORCH-6409): the spare.* ops run `orch.spare` for the signed-in person only."""

import sys
from pathlib import Path

import pytest
from orch import addons, keystore, spare, spare_auto, tickets

from orch_dashboard import actions, spareops

from .test_owner_only import _password
from .test_token_login import live, req  # noqa: F401  (live is a fixture)

ADD = {"name": "spare-mac", "ssh": "spare-mac.local", "sessions": 2}


@pytest.fixture
def root(ws, tmp_path, monkeypatch):
    """A workspace where a guarded orch home pairs with it (the person grant is kept there), with one key."""
    import shutil

    acct = tmp_path / "acct"
    (acct / ".orch-test" / "home").mkdir(parents=True)
    monkeypatch.setattr(addons, "real_home", lambda: acct)
    monkeypatch.setenv("ORCH_HOME", str(acct / ".orch-test" / "home"))
    monkeypatch.setattr(tickets, "agent_tool", lambda *a, **kw: None)  # as in orch's own service
    # orch is not installed in this venv, only on the test's path: the child is told where it is
    src = str(Path(spare.__file__).parents[1])
    code = (
        "import pathlib, sys; sys.path.insert(0, sys.argv.pop(1)); from orch import addons; "
        "acct = pathlib.Path(sys.argv.pop(1)); addons.real_home = lambda: acct; "  # as patched above
        "from orch.spare import main; sys.exit(main())"
    )
    monkeypatch.setattr(
        spareops, "argv", lambda tail: [sys.executable, "-I", "-c", code, src, str(acct), *tail]
    )
    root = Path(shutil.copytree(ws, acct / ".orch-test" / ws.name))
    keystore.add(root, "spare-key", "token", "made-up-sign-in-0123456789")
    keystore.add(root, "a-password", "password", "pw-0123456789abcdef")
    return root


def run(root, op, args, session=True):
    from orch.pagesession import SELF

    return actions.run_op(root, SELF, op, args, session=session)


def test_the_person_adds_chooses_switches_and_removes(root):
    assert run(root, "spare.add", ADD)[:2] == (200, "")
    assert run(root, "spare.use", {"key": "spare-key", "account": "second"})[:2] == (200, "")
    got = spareops.status(root)
    assert [c["name"] for c in got["computers"]] == ["spare-mac"]
    assert got["keys"] == ["spare-key"]  # a password is no sign-in
    assert got["chosen"]["on"] is True and got["chosen"]["account"] == "second"

    assert run(root, "spare.off", {})[0] == 200
    assert spare_auto.settings(root) is None and spareops.status(root)["chosen"]["on"] is False
    assert run(root, "spare.on", {})[0] == 200
    assert spare_auto.settings(root)["key"] == "spare-key"

    assert run(root, "spare.remove", {"name": "spare-mac"})[0] == 200
    assert spare.load()[0] == []


@pytest.mark.parametrize(("op", "args"), [("spare.add", ADD), ("spare.on", {}), ("spare.off", {})])
def test_a_watch_only_request_changes_nothing(root, op, args):
    with pytest.raises(actions.NeedsPerson):
        run(root, op, args, session=False)
    assert spare.load()[0] == [] and spare_auto.saved(root) is None


@pytest.mark.parametrize("mark", ["ORCH_RUN", "ORCH_TICKET"])
def test_a_helpers_own_shell_is_refused_without_the_page(root, monkeypatch, capsys, mark):
    monkeypatch.chdir(root)
    monkeypatch.setenv("ORCH_ROOT", str(root))
    monkeypatch.setenv(mark, "x")
    assert spare.main(["add", "spare-mac", "spare-mac.local"]) == spare.RC_HOLD
    assert spare.main(["use", "spare-key", "second"]) == spare.RC_HOLD
    assert spare.load()[0] == [] and spare_auto.saved(root) is None
    assert "Only a person" in capsys.readouterr().err


def test_what_is_typed_never_becomes_an_option(root):
    status, text, _ = run(root, "spare.add", {**ADD, "ssh": "-oProxyCommand=x"})
    assert status == 422 and "ssh configuration" in text
    status, text, _ = run(root, "spare.use", {"key": "--off", "account": "second"})
    assert status == 422 and "names for project" in text
    assert spare.load()[0] == [] and spare_auto.saved(root) is None


@pytest.mark.parametrize(
    ("op", "args"),
    [
        ("spare.add", {**ADD, "sessions": True}),
        ("spare.add", {**ADD, "name": ""}),
        ("spare.add", {**ADD, "more": 1}),
        ("spare.use", {"key": "spare-key"}),
        ("spare.on", {"key": "spare-key"}),
    ],
)
def test_a_wrong_shape_is_refused_before_anything_runs(root, op, args):
    with pytest.raises(actions.BadRequest):
        run(root, op, args)


@pytest.mark.parametrize("owner", [True, False])
def test_only_the_owner_reads_the_list(live, monkeypatch, owner):  # noqa: F811
    import json

    _root, start, _calls = live
    port = start()
    cookie, page = _password(monkeypatch, owner=owner)
    st, _, body = req(port, "GET", "/api/spare", cookie=cookie, page=page)
    assert st == 200
    assert ("computers" in json.loads(body)) is owner


@pytest.fixture
def reach(root, monkeypatch):
    """Which addresses ssh gets through to: the test's set, never a real connection."""
    up: set[str] = set()

    def ssh(host, script, *_words, **_kw):
        if host not in up:
            return 255, "", f"ssh: Could not resolve hostname {host}: Name or service not known"
        return 0, "cores=8\nload=0.5\ndisk_kb=99999999\nmem_kb=9999999\nsessions=0\n", ""

    monkeypatch.setattr(spare, "_ssh", ssh)
    return up


def rows(root) -> dict:
    return {c["name"]: c for c in spareops.status(root, check=True)["computers"]}


def test_the_check_says_what_to_look_at_and_whether_the_fields_were_mixed_up(root, reach):
    spare.add({"name": "studio", "ssh": "spare-studio", "sessions": 3})
    spare.add({"name": "attic", "ssh": "attic.example"})
    reach.add("studio")
    got = rows(root)
    assert got["studio"]["reached"] is False and "typing mistake" in got["studio"]["help"]
    assert got["studio"]["swap"] is True
    assert "swap" not in got["attic"]  # attic.example cannot be a short name: nothing to turn round
    # an offer, never a change
    assert [c["ssh"] for c in spare.load()[0]] == ["spare-studio", "attic.example"]
    reach.add("spare-studio")
    got = rows(root)["studio"]
    assert got["reached"] and got["room"] and got["help"] is None and "swap" not in got


@pytest.mark.parametrize(
    "other", [{"name": "spare-studio", "ssh": "other"}, {"name": "other", "ssh": "studio"}]
)
def test_a_swap_is_never_offered_over_another_computer(root, reach, other):
    spare.add({"name": "studio", "ssh": "spare-studio"})
    spare.add(other)
    reach.add("studio")
    assert rows(root)["studio"]["swap"] is False


def test_the_plain_list_asks_no_computer(root, monkeypatch):
    spare.add(ADD)
    monkeypatch.setattr(spare, "_ssh", lambda *a, **kw: pytest.fail("asked over ssh"))
    assert spareops.status(root)["computers"] == [ADD]
