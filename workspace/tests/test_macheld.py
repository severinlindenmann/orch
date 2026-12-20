"""What came from This Mac stays on the workspace (message-standard.md §13.1, ORCH-4452): a file noted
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
