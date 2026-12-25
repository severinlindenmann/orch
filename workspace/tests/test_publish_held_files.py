"""ORCH-5514: a pin or a share reads a file, changes it and writes it back. While another program holds that
file (antivirus, OneDrive, a Windows sharing violation) the read used to come back empty, and the write saved
over every earlier pin, link key, name or share record. One failed read now loses nothing, and a file that
stays held is refused before anything is uploaded."""

import json
from pathlib import Path

import pytest

from orch import publish
from orch.errors import Refused


@pytest.fixture(autouse=True)
def no_waits(monkeypatch):
    monkeypatch.setattr(publish, "HELD_WAITS", (0, 0, 0), raising=False)
    monkeypatch.setattr(publish.net, "load_service", lambda *a: {"url": "https://p.example"})
    from orch import look

    monkeypatch.setattr(look, "link_previews", lambda root: False)


def hold(monkeypatch, name: str, times: int | None = 1) -> list:
    """The next `times` reads of the file called `name` fail like a Windows sharing violation
    (None: every read)."""
    real, left, seen = Path.read_text, [times], []

    def read_text(self, *a, **k):
        if self.name == name and (left[0] is None or left[0] > 0):
            if left[0] is not None:
                left[0] -= 1
            seen.append(self)
            raise PermissionError(13, "The process cannot access the file", str(self))
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", read_text)
    return seen


def server(monkeypatch, new_id="f_new1") -> list:
    calls = []

    def api(root, method, path, body=None, **k):
        if (method, path) == ("GET", "/v1/whoami"):  # what the server can do; sends no file, not counted
            return {}
        calls.append((method, path.split("?")[0]))
        if method == "DELETE":
            return {}
        if body is not None:
            for _ in body:  # the upload is read to its end
                pass
        return {"id": new_id, "url": f"https://p.example/f/{new_id}", "size": 5, "expires_at": None}

    monkeypatch.setattr(publish, "_api", api)
    return calls


def seed(proj) -> dict:
    """Two earlier shares in every file a share writes."""
    old = {
        "keys.json": {"f_old1": "a2V5MQ", "f_old2": "a2V5Mg"},
        "file-names.json": {"f_old1": "one.pdf", "f_old2": "two.pdf"},
        "shares.json": {
            "synced_at": None,
            "files": {"f_old1": {"name": "one.pdf", "note": "first"}, "f_old2": {"name": "two.pdf"}},
            "apps": [],
        },
    }
    d = publish._keys_path(proj).parent
    d.mkdir(parents=True, exist_ok=True)
    for name, body in old.items():
        (d / name).write_text(json.dumps(body), encoding="utf-8")
    return old


def stored(proj, name: str) -> dict:
    return json.loads((publish._keys_path(proj).parent / name).read_text(encoding="utf-8"))


def a_file(proj) -> Path:
    f = proj / "hello.txt"
    f.write_text("hello", encoding="utf-8")
    return f


def test_a_pin_after_one_failed_read_of_pins_json_keeps_every_earlier_pin(proj, monkeypatch):
    for name in ("app-one", "app-two", "app-three"):
        publish.pin(proj, name)
    seen = hold(monkeypatch, "pins.json")
    publish.pin(proj, "app-four")
    assert seen
    assert [p["id"] for p in publish.pins(proj)] == ["app-one", "app-two", "app-three", "app-four"]


def test_a_pin_is_refused_while_pins_json_stays_held_and_nothing_is_saved_over(proj, monkeypatch):
    for name in ("app-one", "app-two"):
        publish.pin(proj, name)
    before = publish._pins_path(proj).read_bytes()
    hold(monkeypatch, "pins.json", None)
    with pytest.raises(Refused, match="pins.json right now.*Try again"):
        publish.pin(proj, "app-three")
    with pytest.raises(Refused):
        publish.pin(proj, "app-one", on=False)
    assert publish._pins_path(proj).read_bytes() == before


@pytest.mark.parametrize("name", ["keys.json", "file-names.json", "shares.json"])
def test_a_share_after_one_failed_read_keeps_every_earlier_entry(proj, monkeypatch, name):
    old = seed(proj)
    server(monkeypatch)
    seen = hold(monkeypatch, name)
    res = publish.share_file(proj, a_file(proj), None, False, note="new one")
    assert seen
    key = res["link"].split("#k=")[1]
    assert stored(proj, "keys.json") == {**old["keys.json"], "f_new1": key}
    assert stored(proj, "file-names.json") == {**old["file-names.json"], "f_new1": "hello.txt"}
    files = stored(proj, "shares.json")["files"]
    assert files["f_old1"] == {"name": "one.pdf", "note": "first"} and files["f_old2"] == {"name": "two.pdf"}
    assert files["f_new1"]["name"] == "hello.txt" and files["f_new1"]["note"] == "new one"


@pytest.mark.parametrize("name", ["keys.json", "file-names.json", "shares.json"])
def test_a_share_is_refused_before_the_upload_while_a_file_stays_held(proj, monkeypatch, name):
    old = seed(proj)
    calls = server(monkeypatch)
    hold(monkeypatch, name, None)
    with pytest.raises(Refused, match=f"{name} right now"):
        publish.share_file(proj, a_file(proj), None, False)
    assert calls == []  # nothing left this computer
    monkeypatch.undo()
    assert {n: stored(proj, n) for n in old} == old


def test_keys_json_held_only_after_the_upload_takes_the_upload_back(proj, monkeypatch):
    """The read before the upload passes, then another program takes keys.json and keeps it: no uploaded file
    is left without its key."""
    old = seed(proj)
    calls = server(monkeypatch)
    real, state = Path.read_text, {"n": 0}

    def read_text(self, *a, **k):
        if self.name == "keys.json":
            state["n"] += 1
            if state["n"] > 1:
                raise PermissionError(13, "The process cannot access the file", str(self))
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", read_text)
    with pytest.raises(Refused, match="Nothing was shared"):
        publish.share_file(proj, a_file(proj), None, False)
    assert calls == [("POST", "/v1/files"), ("DELETE", "/v1/files/f_new1")]
    monkeypatch.undo()
    assert {n: stored(proj, n) for n in old} == old


def test_the_name_and_the_record_held_after_the_upload_never_fail_the_share(proj, monkeypatch):
    old = seed(proj)
    server(monkeypatch)
    real, state = Path.read_text, {"n": 0}

    def read_text(self, *a, **k):
        if self.name in ("file-names.json", "shares.json"):
            state["n"] += 1
            if state["n"] > 2:  # the two reads before the upload pass
                raise PermissionError(13, "The process cannot access the file", str(self))
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", read_text)
    res = publish.share_file(proj, a_file(proj), None, False)
    monkeypatch.undo()
    assert stored(proj, "keys.json")["f_new1"] == res["link"].split("#k=")[1]
    assert stored(proj, "file-names.json") == old["file-names.json"]
    assert stored(proj, "shares.json") == old["shares.json"]


def test_a_delete_and_a_list_leave_held_files_as_they_are(proj, monkeypatch):
    old = seed(proj)
    publish.pin(proj, "f_old1")
    pins = publish._pins_path(proj).read_bytes()
    server(monkeypatch)
    monkeypatch.setattr(publish, "_all_files", lambda *a, **k: [{"id": "f_old2", "size": 1}])
    for name in (*old, "pins.json"):
        hold(monkeypatch, name, None)
    assert publish.delete(proj, "f_old1") == "file"  # the server did it; the entries here stay for now
    publish._sync_ledger(proj, [{"id": "f_old2", "size": 1}], [])
    monkeypatch.undo()
    assert {n: stored(proj, n) for n in old} == old
    assert publish._pins_path(proj).read_bytes() == pins


def test_a_new_app_link_after_one_failed_read_keeps_the_other_apps_links(proj, monkeypatch):
    path = publish._tokens_path(proj)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"app-one": "t1", "app-two": "t2"}), encoding="utf-8")
    monkeypatch.setattr(
        publish, "_api", lambda *a, **k: {"name": "app-new", "url": "https://x", "view_token": "t3"}
    )
    seen = hold(monkeypatch, "view-tokens.json")
    publish.app_settings(proj, "app-new", None, None, None, False, True)
    assert seen
    assert json.loads(path.read_text(encoding="utf-8")) == {"app-one": "t1", "app-two": "t2", "app-new": "t3"}


def hold_after(monkeypatch, name: str, reads: int, times: int | None = None) -> None:
    """The first `reads` reads of `name` pass, then `times` reads fail (None: every later one)."""
    real, state = Path.read_text, {"n": 0}

    def read_text(self, *a, **k):
        if self.name == name:
            state["n"] += 1
            if state["n"] > reads and (times is None or state["n"] <= reads + times):
                raise PermissionError(13, "The process cannot access the file", str(self))
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", read_text)


def seed_to_replace(proj) -> tuple[dict, str]:
    """seed(), with a key of the real length for f_old1: a replace encrypts with it."""
    old = seed(proj)
    old["keys.json"]["f_old1"] = publish.b64u(bytes(32))
    (publish._keys_path(proj).parent / "keys.json").write_text(json.dumps(old["keys.json"]), encoding="utf-8")
    return old, old["keys.json"]["f_old1"]


def test_a_done_replace_is_not_reported_as_failed_when_keys_json_is_held_afterwards(proj, monkeypatch):
    _, key = seed_to_replace(proj)
    calls = server(monkeypatch, "f_old1")
    hold_after(monkeypatch, "keys.json", 2)  # the key to reuse and the check before the upload
    res = publish.share_file(proj, a_file(proj), None, False, replace="f_old1")
    assert calls == [("PUT", "/v1/files/f_old1")]
    assert res["link"].endswith(f"#k={key}")


def test_a_replace_never_forgets_no_preview_because_of_a_held_record(proj, monkeypatch):
    old, _ = seed_to_replace(proj)
    old["shares.json"]["files"]["f_old1"]["preview"] = "off"
    (publish._keys_path(proj).parent / "shares.json").write_text(
        json.dumps(old["shares.json"]), encoding="utf-8"
    )
    server(monkeypatch, "f_old1")
    hold_after(monkeypatch, "shares.json", 1, 1)  # the check passes, the read of the choice fails once
    res = publish.share_file(proj, a_file(proj), None, False, replace="f_old1")
    assert res["preview"] == {"on": False}
    assert stored(proj, "shares.json")["files"]["f_old1"]["preview"] == "off"


def test_a_new_app_link_is_still_given_when_it_cannot_be_saved(proj, monkeypatch, capsys):
    path = publish._tokens_path(proj)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"app-one": "t1"}), encoding="utf-8")
    monkeypatch.setattr(
        publish, "_api", lambda *a, **k: {"name": "app-new", "url": "https://x", "view_token": "t3"}
    )
    hold_after(monkeypatch, "view-tokens.json", 1)  # held only after the server made the link
    res = publish.app_settings(proj, "app-new", new_token=True)
    assert res["link"] == "https://x/?token=t3"
    assert "could not be saved" in capsys.readouterr().err
    monkeypatch.undo()
    assert json.loads(path.read_text(encoding="utf-8")) == {"app-one": "t1"}


def test_a_list_still_answers_when_the_record_cannot_be_saved(proj, monkeypatch):
    """A full disk: `orch publish list` only reads, so it shows the server's list instead of 'could not save
    this'; the record on this computer stays as it was."""
    import errno

    old = seed(proj)
    monkeypatch.setattr(
        publish, "_all_files", lambda *a, **k: [{"id": "f_old2", "size": 1, "expires_at": None}]
    )
    monkeypatch.setattr(publish, "_api", lambda *a, **k: {"items": []})

    def full(*a, **k):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(publish.net, "write_atomic", full)
    got = publish.list_all(proj)
    monkeypatch.undo()
    assert [f["id"] for f in got["files"]] == ["f_old2"]
    assert got["files"][0]["name"] == "two.pdf"
    assert not got.get("unreachable")
    assert {n: stored(proj, n) for n in old} == old
