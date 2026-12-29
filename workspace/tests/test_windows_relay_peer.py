"""The Mac half of the Windows relay round trip (e2e/windows/relay-peer.py) against the real relay commands:
it runs as a helper, so what it sends must be something orch lets a helper send."""

import hashlib
import importlib.util
import subprocess
from pathlib import Path

import fakes

SCRIPT = Path(__file__).resolve().parents[2] / "e2e" / "windows" / "relay-peer.py"
WINDOWS = "ws_windows001"


def _message(mid, kind, body):
    return {"schema": "orch.msg/1", "id": mid, "from": WINDOWS, "to": fakes.WS, "type": kind,
            "created_at": "2026-12-29T00:00:00Z", "body": body}  # fmt: skip


def test_the_peer_answers_the_text_and_sends_the_file_back(proj, run, rel, monkeypatch):
    relay = rel
    both = {"text": True, "files": True, "delegate": False, "start": False}
    relay.snapshot["workspaces"]["workspaces"] = [
        {
            "id": WINDOWS,
            "name": "Windows smoke",
            "online": True,
            "tags": [],
            "can_send": both,
            "accepts_from": both,
        }
    ]
    assert run("relay", "connect", relay.url, "--workspace", fakes.WS, "--token", relay.token)[0] == 0
    data = b"file from windows\r\n"
    digest = hashlib.sha256(data).hexdigest()
    blob = {"blob_id": "b_" + digest[:16], "size": len(data), "sha256": digest}
    relay.blobs[blob["blob_id"]] = data

    spec = importlib.util.spec_from_file_location("relay_peer", SCRIPT)
    peer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(peer)

    def orch(ws, *args):
        if args[:2] == ("relay", "inbox") and not relay.inbox:  # arrives after the script started
            relay.inbox += [
                _message("m_wintext000000001", "text", {"text": "windows ping abcd1234"}),
                _message("m_winfile000000001", "file", {"name": "win.txt", **blob}),
            ]
        code, out, err = run(*(a for a in args if a not in ("--wait", "20")))
        return subprocess.CompletedProcess(args, code, out, err)

    monkeypatch.setattr(peer, "orch", orch)
    monkeypatch.setenv("E2E_RELAY_PEER", WINDOWS)
    monkeypatch.setenv("ORCH_AGENT", "claude")
    monkeypatch.setattr("sys.argv", ["relay-peer.py", str(proj), "5"])
    said = []
    monkeypatch.setattr(peer, "say", said.append)
    assert peer.main() == 0, said
    assert [m["type"] for m in relay.sent if m["to"] == WINDOWS and "abcd1234" in str(m["body"])] == ["text"]
    assert any(m["type"] == "file" for m in relay.sent)
