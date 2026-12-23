"""ORCH-5075: the dashboard's "Share a file" with the real `orch publish file` behind it, against the fake
publish server: a secrets file is refused like on the command line, and a file keeps its own name.
The add-on's own tests run without the core's `cryptography`: they only look at what the command is given."""

import base64
import subprocess
import sys
from pathlib import Path

import pytest
from fakes import WS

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

    def _share(name):
        args = {"name": name, "data": base64.b64encode(b"A=1").decode()}
        return actions.share_file(proj, "orch", args)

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
