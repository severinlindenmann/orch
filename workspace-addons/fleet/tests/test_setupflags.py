"""orch server setup with flags only: they become a fleet file with the shipped versions and checksums (ORCH-4543)."""

# ruff: noqa: F811 - tests take the imported fixture by its name
import json
import subprocess

import pytest
from test_serversetup import _ff, _setup
from test_serversetup import server as fake_server  # noqa: F401 - a fixture, used by its name

from orch_fleet import checks, cli, fleetfile, pinned, releases, runstate, serversetup, setupflags, store
from orch_fleet.fleetfile import Refused

COMMIT = "713bf75708af8d444568acc9259428605979e9df"
RELAY = ["--role", "relay", "--relay-host", "relay.example.com", "--private-if", "wt0"]
BOTH = [*RELAY, "--role", "publish", "--publish-host", "publish.example.com"]


@pytest.fixture(autouse=True)
def known_commit(monkeypatch):
    monkeypatch.setattr(releases, "orch_commit", lambda: COMMIT)


class Root:
    def __init__(self, euid=0):
        self._euid = euid

    def euid(self):
        return self._euid


def build(argv, sysm=None, secret_check=None):
    args = cli._parser().parse_args(["server", "setup", *argv])
    return setupflags.build(args, sysm or Root(), secret_check, serversetup.status)


def test_flags_stand_for_a_fleet_file(state_dir):
    ff = build([*BOTH, "--apps", "kiri", "--keep-public-ssh"], secret_check=cli._secret_check)
    s, listed = ff.server, releases.load()
    assert s["roles"] == ["relay", "publish"] and s["private_if"] == "wt0" and s["apps"] == "kiri"
    assert s["relay"] == {"host": "relay.example.com"} and s["publish"] == {"host": "publish.example.com"}
    assert s["firewall"] == {"enabled": True, "keep_public_ssh": True}
    assert ff.data["releases"] == {"orch": {"commit": COMMIT}, **{n: listed[n] for n in releases.NAMES}}
    assert ff.flags and not state_dir.exists()  # nothing is written before the setup itself


def test_only_a_relay_needs_no_kiri():
    ff = build([*RELAY, "--firewall", "off"])
    assert set(ff.data["releases"]) == {"orch", "relay"}
    assert ff.server["firewall"]["enabled"] is False and ff.server["apps"] == "none"


@pytest.mark.parametrize(
    ("argv", "says"),
    [
        (["--private-if", "wt0"], "--role relay, --role publish or both"),
        (["--role", "relay", "--private-if", "wt0"], "--role relay needs --relay-host"),
        ([*RELAY, "--publish-host", "p.example.com"], "without --role publish"),
        (["--role", "relay", "--relay-host", "https://x", "--private-if", "wt0"], "not a public host name"),
        ([*RELAY, "--role", "publish", "--publish-host", "relay.example.com"], "two different host names"),
        (RELAY[:4], "--private-if is missing"),
        ([*RELAY[:4], "--private-if", "a b"], "not a network interface name"),
        ([*RELAY, "--apps", "kiri"], "--apps kiri needs --role publish"),
        ([*BOTH, "--apps", "kiri", "--firewall", "off"], "--apps kiri needs the firewall"),
    ],
)
def test_wrong_flags_are_refused_in_words_about_flags(argv, says):
    with pytest.raises(Refused) as e:
        build(argv)
    assert says in str(e.value) and "Line " not in str(e.value)


def test_needs_root():
    with pytest.raises(Refused, match="as root"):
        build(RELAY, Root(1000))


@pytest.mark.parametrize(
    "text", [None, "{", "{}", '{"schema": "orch.fleet-releases/1", "relay": {"version": "1.0.0"}}']
)
def test_without_a_whole_list_nothing_starts(tmp_path, monkeypatch, state_dir, text):
    f = tmp_path / "releases.json"
    if text is not None:
        f.write_text(text)
    monkeypatch.setattr(releases, "FILE", f)
    with pytest.raises(Refused, match="no download can be checked. Nothing was changed"):
        build(RELAY)
    assert not state_dir.exists()


def test_the_shipped_list_is_whole():
    assert releases.load()["schema"] == releases.SCHEMA


def test_a_download_that_differs_from_the_list_is_refused(tmp_path):
    rel = build(RELAY).data["releases"]["relay"]
    url, sums_url, name = pinned.source("relay", rel["version"], "x86_64")

    class Changed(pinned.System):
        def arch(self):
            return "x86_64"

        def fetch(self, u, dest, max_bytes=0):
            dest.write_bytes({url: b"other", sums_url: f"{rel['sha256']['x86_64']}  {name}\n".encode()}[u])

    with pytest.raises(Refused, match="the file was changed"):
        pinned.server_binary("relay", rel, Changed(), tmp_path)
    assert not list(tmp_path.glob("relay-v*"))


def test_setup_with_flags_twice_then_the_checks_find_their_file(
    tmp_path, fake_server, state_dir, monkeypatch, capsys
):
    st = store.FileStore(tmp_path / "store")
    seen = []
    monkeypatch.setattr(checks, "schedule", lambda ff, s, p, tool, file: seen.append(file) or "ok")
    ff = build(RELAY, fake_server)
    first = _setup(ff, fake_server, st, state_dir)
    assert {"step": "saved settings", "outcome": "changed", "line": str(ff.path)} in first
    assert json.loads((state_dir / "server.json").read_text())["from"] == "flags"
    second = _setup(build(RELAY, fake_server), fake_server, st, state_dir)
    assert [x["step"] for x in second if x["outcome"] == "changed"] == []

    saved = state_dir / "server-setup.yaml"
    assert set(seen) == {str(saved.resolve())} and saved.stat().st_mode & 0o777 == 0o600
    assert (
        fleetfile.load(saved, cli._secret_check).data == ff.data
    )  # the daily checks read it as any fleet file
    monkeypatch.setattr("orch_fleet.firewall.if_addr", lambda *a: "100.64.0.7")
    assert cli.main(["server", "check"]) == 0


def test_a_server_set_up_from_a_file_refuses_flags(tmp_path, fake_server, state_dir):
    _setup(_ff(tmp_path), fake_server, store.FileStore(tmp_path / "store"), state_dir)
    with pytest.raises(Refused, match="set up from a fleet file"):
        build(BOTH)
    assert not (state_dir / "server-setup.yaml").exists()


def test_a_server_with_workspaces_refuses_flags(state_dir):
    runstate.write_state({"version": 1, "install": "kunde-x", "objects": {}})
    with pytest.raises(Refused, match="set up from a fleet file"):
        build(RELAY)


def test_a_role_left_out_later_is_refused(tmp_path, fake_server, state_dir):
    fake_server.kiri = releases.load()["kiri"]["version"]
    _setup(build(BOTH, fake_server), fake_server, store.FileStore(tmp_path / "store"), state_dir)
    with pytest.raises(Refused, match="also runs publish.*--role publish --publish-host publish.example.com"):
        build(RELAY)


def test_an_older_orch_never_puts_an_older_program_back(monkeypatch):
    monkeypatch.setattr(pinned, "installed_version", lambda role, sysm: "99.10.0")
    with pytest.raises(Refused, match="Update orch first"):
        build(RELAY)


def test_file_and_flags_together_or_neither(capsys):
    assert cli.main(["server", "setup", "fleet.yaml", *RELAY]) == 2
    assert "not both" in capsys.readouterr().err
    assert cli.main(["server", "setup"]) == 2
    assert "or flags: orch server setup --role relay" in capsys.readouterr().err


def test_check_without_a_file_on_a_server_set_up_from_one(capsys):
    assert cli.main(["server", "check"]) == 2
    assert "--file <fleet.yaml>" in capsys.readouterr().err


def test_a_failed_run_names_the_same_flags_to_run_again(monkeypatch, state_dir, capsys):
    monkeypatch.setattr(serversetup, "RealSystem", Root)

    def boom(*a, **k):
        raise Refused("no")

    monkeypatch.setattr(serversetup, "setup", boom)
    assert cli.main(["server", "setup", *RELAY, "--keep-public-ssh"]) == 2
    again = json.loads((state_dir / "result.json").read_text())["again"]
    assert again == "Fix it, then run again: orch server setup " + " ".join([*RELAY, "--keep-public-ssh"])


# --- which orch this is -------------------------------------------------------------------------------------------


@pytest.fixture
def real_commit(monkeypatch, known_commit):
    monkeypatch.undo()
    monkeypatch.setattr(releases, "_from_install", lambda: None)
    return releases.orch_commit


def test_commit_from_the_source_download(tmp_path, real_commit):
    """GitHub's source download carries the commit: git archive fills the file in as GitHub does."""
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*a, **k):
        return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com", *a],
                              check=True, capture_output=True, **k).stdout  # fmt: skip

    git("init", "-q")
    for name in ("commit.txt", ".gitattributes"):
        (repo / name).write_bytes(releases.COMMIT_FILE.with_name(name).read_bytes())
    git("add", "-A")
    git("commit", "-q", "-m", "x")
    out = tmp_path / "download"
    out.mkdir()
    subprocess.run(["tar", "-x", "-C", str(out)], input=git("archive", "HEAD"), check=True)
    assert real_commit(out) == git("rev-parse", "HEAD").decode().strip()


def test_commit_from_the_shared_orch_of_the_server(tmp_path, real_commit):
    here = tmp_path / "x" / "venv" / "lib" / "orch_fleet"
    here.mkdir(parents=True)
    (tmp_path / "x" / "installed").write_text(COMMIT + "\nfleet\n")
    assert real_commit(here) == COMMIT


def test_unknown_commit_is_refused(tmp_path, real_commit):
    with pytest.raises(Refused, match="which version of orch"):
        real_commit(tmp_path)
