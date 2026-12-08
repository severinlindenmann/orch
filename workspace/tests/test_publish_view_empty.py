"""Owner feedback 14 Nov (W12): no publish server means an empty Shared links page, not an error."""

import json

from orch import publish


def test_view_without_a_publish_server_is_the_plain_empty_page(proj, run):
    assert run("init")[0] == 0
    v = publish.view(proj)
    assert v["schema"] == "orch.addon-view/1"
    # no "Share a file" (it would only fail without a server): the button connects, drawn as the paste box
    assert v["header"]["button"] == {"label": "Connect", "action": {"op": "link.connect"}}
    assert v["header"]["status"]["label"] == "Not connected yet"
    first = v["blocks"][0]
    assert first["type"] == "list" and first["items"] == []
    assert first["empty"]["title"] == "Publish isn't connected yet"
    assert "Paste it here to connect" in first["empty"]["text"]
    json.dumps(v)


def test_the_cli_view_answers_instead_of_refusing(proj, run):
    assert run("init")[0] == 0
    assert run("addon", "add", "publish", "--yes")[0] == 0
    code, out, err = run("publish", "view", "--json")
    assert code == 0, (out, err)
    assert json.loads(out)["blocks"][0]["empty"]["title"] == "Publish isn't connected yet"


def test_shared_file_keeps_actions_with_stop_sharing_in_danger_tone(proj, monkeypatch):
    monkeypatch.setattr(publish.net, "load_service", lambda *a: {})
    monkeypatch.setattr(
        publish,
        "list_all",
        lambda *a, **kw: {
            "files": [{"id": "f_demo123", "name": "Workshop agenda.pdf", "expires_at": None}],
            "apps": [],
        },
    )
    v = publish.view(proj)
    (row,) = [i for b in v["blocks"] if b.get("type") == "list" for i in b["items"]]
    assert [(a["label"], a["action"]["op"]) for a in row["actions"]] == [
        ("Copy link", "link.copy"),
        ("Extend", "link.extend"),
        ("Pin", "link.pin"),
        ("Stop sharing", "link.stop"),
    ]
    assert row["actions"][-1]["tone"] == "bad"
    assert all(a.get("tone") != "bad" for a in row["actions"][:-1])
    assert all(a["action"]["args"] == {"id": "f_demo123"} for a in row["actions"])
