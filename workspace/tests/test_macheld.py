"""What came from This Mac stays on the workspace (mac.md §2.1, ORCH-4452): a file noted
by Personal's This Mac part is refused at the one door every relay upload passes (relay.scan_blob), also
as a copy under another name, and the phone view keeps it as on the computer only."""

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
