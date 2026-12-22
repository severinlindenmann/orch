"""What came from This Mac stays on the workspace (mac.md §2.1, ORCH-4452): a file noted
by Personal's This Mac part is refused at the one door every relay upload passes (relay.scan_blob), also
as a copy under another name, and the phone view keeps it as on the computer only."""

import io
import tarfile
import tomllib
from types import SimpleNamespace

import pytest

from orch import macheld, phone_view, relay
from orch.errors import Refused

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 40


def test_a_file_from_the_mac_never_goes_through_the_relay(tmp_path):
    (tmp_path / ".orch").mkdir()
    relay.scan_blob(PNG, root=tmp_path)  # not noted: goes
    macheld.add(tmp_path, PNG, "mac-screenshot.png")
    with pytest.raises(Refused, match="came from your Mac") as e:
        relay.scan_blob(PNG, root=tmp_path, name="proof-copy.png")
    assert getattr(e.value, "mac_held", False)
    relay.scan_blob(PNG + b"x", root=tmp_path)  # other bytes: not held


def test_the_phone_view_keeps_it_on_the_computer(tmp_path):
    (tmp_path / ".orch").mkdir()
    macheld.add(tmp_path, PNG)
    assert phone_view._scan_verdict(tmp_path, PNG, "shot.png", photo_ok=True) == "mac"
    assert phone_view._away_why(PNG, "shot.png", "mac") == "local"
    assert "stays on the workspace" in phone_view._skip_why("mac")


def test_the_list_keeps_only_hashes_and_never_forgets_one(tmp_path):
    (tmp_path / ".orch").mkdir()
    for i in range(5):
        macheld.add(tmp_path, b"file %d" % i)
    raw = (tmp_path / ".orch" / "local" / "mac-held.json").read_text()
    assert "file 0" not in raw and len(macheld._load(tmp_path)) == 5
    assert macheld.held(tmp_path, b"file 0") and not macheld.held(None, b"file 4")


def test_an_unreadable_list_holds_every_file_and_is_never_overwritten(tmp_path):
    """Security review ORCH-4659 L3: a list that is there but cannot be read fails closed."""
    (tmp_path / ".orch").mkdir()
    macheld.add(tmp_path, PNG)
    p = tmp_path / ".orch" / "local" / "mac-held.json"
    p.write_text("{not json", encoding="utf-8")
    assert macheld.held(tmp_path, b"any other file") and macheld.hashes(tmp_path) is None
    with pytest.raises(Refused, match="cannot read its list"):
        relay.scan_blob(b"any other file", root=tmp_path)
    with pytest.raises(Refused, match="cannot read its list"):
        macheld.add(tmp_path, b"new from the Mac")
    assert p.read_text(encoding="utf-8") == "{not json"  # the old hashes are not written over
    p.unlink()  # no list at all: nothing came from the Mac yet
    assert not macheld.held(tmp_path, b"any other file") and macheld.hashes(tmp_path) == frozenset()


def test_a_file_from_this_mac_is_never_shared_by_link(tmp_path):
    """Security review ORCH-4659 M1: orch publish refuses a Mac file alone, in a folder and in an app."""
    from orch import publish

    (tmp_path / ".orch").mkdir()
    art = tmp_path / ".orch" / "tickets" / "t_abc123" / "artifacts"
    art.mkdir(parents=True)
    shot = art / "mac-screenshot-1.png"
    shot.write_bytes(PNG)
    copy = tmp_path / "site" / "pic.png"
    copy.parent.mkdir()
    (copy.parent / "index.html").write_text("<img src=pic.png>")
    copy.write_bytes(PNG)  # a copy under another name, outside the ticket
    assert publish.check(tmp_path, copy.parent)["kind"] == "folder"  # not held yet: goes
    macheld.add(tmp_path, PNG, shot.name)
    for path in (shot, copy, copy.parent):
        with pytest.raises(Refused, match="came from your Mac") as e:
            publish.check(tmp_path, path)
        assert getattr(e.value, "mac_held", False)
    (copy.parent / "app.toml").write_text('name = "demo"\n')
    with pytest.raises(Refused, match="came from your Mac"):
        publish.pack(copy.parent, root=tmp_path, name="demo")
    copy.write_bytes(PNG + b"x")  # other bytes: shared as before
    assert publish.check(tmp_path, copy)["kind"] == "file"


@pytest.mark.parametrize("reach", [None, "private", "public"])
@pytest.mark.parametrize("auth", [None, True, False])
def test_an_app_manifest_from_this_mac_is_held_with_every_override(tmp_path, reach, auth):
    """Security review ORCH-4688: --reach and the sign-in options rewrite app.toml; the file as it came from
    the Mac is checked before that, also when the override changes nothing."""
    from orch import publish

    (tmp_path / ".orch").mkdir()
    app = tmp_path / "site"
    app.mkdir()
    (app / "index.html").write_text("hello", encoding="utf-8")
    manifest = b'name = "demo"\r\nstack = "static"\r\nreach = "private"\r\n# a private line\r\n'
    (app / "app.toml").write_bytes(manifest)

    def packed():
        return publish.pack(app, reach, auth, root=tmp_path, name="demo")

    with tarfile.open(fileobj=io.BytesIO(packed())) as tar:  # not held: goes, with the override
        sent = tomllib.loads(tar.extractfile("app.toml").read().decode("utf-8"))
    assert sent["reach"] == (reach or "private") and sent.get("auth") == auth
    macheld.add(tmp_path, manifest, "app.toml")
    with pytest.raises(Refused, match="app.toml: This file came from your Mac") as e:
        packed()
    assert getattr(e.value, "mac_held", False)
    (tmp_path / ".orch" / "local" / "mac-held.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(Refused, match="cannot read its list"):
        packed()


def test_values_of_an_env_file_from_this_mac_are_held(tmp_path, monkeypatch):
    """`orch publish env set --from <file>` sends values out of the file: the file is checked first."""
    from orch import cli_clients, publish

    (tmp_path / ".orch").mkdir()
    env = tmp_path / "settings.env"
    env.write_bytes(b"COLOR=blue\r\nSIZE=big\r\n")

    def values(names):
        return publish.env_values(names, str(env), None, None, tmp_path)

    assert values([]) == {"COLOR": "blue", "SIZE": "big"}
    macheld.add(tmp_path, env.read_bytes(), env.name)
    for names in ([], ["COLOR"]):
        with pytest.raises(Refused, match="came from your Mac"):
            values(names)
    sent = []
    monkeypatch.setattr(publish, "_api", lambda *a, **k: sent.append(a))
    args = SimpleNamespace(esub="set", app="demo", names=[], from_file=str(env))
    with pytest.raises(Refused, match="came from your Mac"):  # the command itself checks too
        cli_clients._run_env(args, tmp_path, None)
    assert not sent
    (tmp_path / ".orch" / "local" / "mac-held.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(Refused, match="cannot read its list"):
        values([])


@pytest.mark.parametrize("data", [b"one private line\r\n", b"one private line\n", b"one private line"])
def test_a_mac_file_piped_as_a_value_is_held(tmp_path, data):
    from orch import publish

    (tmp_path / ".orch").mkdir()

    def value():
        pipe = io.TextIOWrapper(io.BytesIO(data), encoding="utf-8")
        return publish.env_values(["NOTE"], None, pipe, None, tmp_path)

    assert value() == {"NOTE": "one private line"}
    macheld.add(tmp_path, data, "note.txt")
    with pytest.raises(Refused, match="came from your Mac"):
        value()
    (tmp_path / ".orch" / "local" / "mac-held.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(Refused, match="cannot read its list"):
        value()
