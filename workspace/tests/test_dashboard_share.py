"""ORCH-5075: the dashboard's "Share a file" with the real `orch publish file` behind it, against the fake
publish server: a secrets file is refused like on the command line, and a file keeps its own name.
The add-on's own tests run without the core's `cryptography`: they only look at what the command is given."""

import base64
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fakes import WS

from orch import publish

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "workspace-addons" / "dashboard" / "src"))
pytest.importorskip("orch_dashboard.actions")
from orch_dashboard import actions  # noqa: E402


@pytest.fixture
def share(proj, run, pub, monkeypatch):
    assert run("publish", "connect", pub.url, "--workspace", WS, "--token", pub.token)[0] == 0

    def in_process(argv, **kw):
        return subprocess.CompletedProcess(argv, *run(*argv[1:]))

    monkeypatch.setattr(actions, "_run", in_process)
    monkeypatch.setattr(actions, "publish_connected", lambda root, orch_bin: True)

    def _share(name, raw=b"A=1", **kw):
        up = "ab" * 16
        for at in range(0, len(raw), actions.SHARE_PIECE):
            data = base64.b64encode(raw[at : at + actions.SHARE_PIECE]).decode()
            actions.share_piece(proj, "orch", {"upload": up, "at": at, "size": len(raw), "data": data})
        return actions.share_file(proj, "orch", {"name": name, "upload": up, **kw})

    return _share


@pytest.mark.parametrize("name", [".env", ".env.local", ".netrc", "id_rsa", "server.pem", "k" * 118 + ".pem"])
def test_a_secrets_file_is_refused_with_the_sentence_of_the_command_line(proj, run, pub, share, name):
    (proj / name).write_bytes(b"A=1")
    code, _, err = run("publish", "file", name)
    assert code != 0 and "looks like a key or a secrets file" in err
    status, text, out = share(name)
    assert status == 422 and out is None
    assert text == err.strip().splitlines()[0].removeprefix("Refused: ")
    assert pub.files == {}  # nothing was uploaded
    assert not any((proj / ".orch" / "run" / "share").iterdir())


def test_a_file_is_shared_under_exactly_its_own_name(run, pub, share):
    name = "Angebot Zürich Größe (Entwurf).md"
    status, text, out = share(name)
    assert (status, text) == (200, "") and out["name"] == name and len(pub.files) == 1
    assert name in run("publish", "list")[1]


def test_a_20_mb_file_with_days_and_a_note(proj, run, pub, share):
    """ORCH-5077: over the old 3 MB; the days reach the server, the note is in the file the reader opens."""
    raw = os.urandom(1024) * (20 * 1024)
    status, text, out = share("deck.pptx", raw, days=30, note="Slides for Monday")
    assert (status, text) == (200, "")
    key = json.loads(publish._keys_path(proj).read_text())[out["id"]]
    head, content = publish.decrypt(pub.files[out["id"]], publish.b64u_decode(key))
    assert content == raw and head["note"] == "Slides for Monday"
    assert any("days=30" in path for method, path, _, _ in pub.calls if method == "POST")


def test_the_limit_is_the_servers_own(proj, run, pub, share):
    pub.me = {**pub.me, "max_file_mb": 4}
    run("publish", "whoami")  # what the dashboard's own "is sharing set up" check runs before each share
    with pytest.raises(actions.BadRequest, match="over 4 MB"):
        share("big.bin", b"x" * (5 * 1024 * 1024))
    assert pub.files == {}
