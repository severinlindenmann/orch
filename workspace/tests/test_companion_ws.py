"""orch Companion's view of this computer's workspaces (ORCH-1722): only set-up workspaces, no secrets, an
additive start that never stops anything, the "Start with my Mac" switch and the once-per-boot login start."""

import argparse
import json

import pytest

from orch import addons, cli_workspace, services, tickets
from orch import companion_ws as cw
from orch.errors import Refused


def _ws(tmp_path, name, addons_on=("dashboard",)):
    root = tmp_path / name
    (root / ".orch").mkdir(parents=True)
    for a in addons_on:
        addons.record_consent(root, a)
    return root.resolve()


@pytest.fixture
def fake(monkeypatch):
    """Two background add-ons per workspace; running.json in memory; services.start recorded."""
    state = {"running": [], "starts": [], "retired": 0}
    monkeypatch.setattr(
        services,
        "_services",
        lambda root: {"dashboard": {"background": True}, "automation": {"background": True}},
    )
    monkeypatch.setattr(services, "running", lambda **_: list(state["running"]))

    def start(root, only=None, envs=None, retire=True):
        state["starts"].append((str(root), sorted(only or []), retire))
        rows = []
        for n in sorted(only or []):
            state["running"].append({"workspace": str(root), "addon": n, "pid": 1})
            rows.append({"addon": n, "running": True})
        return rows

    monkeypatch.setattr(services, "start", start)
    monkeypatch.setattr(services, "_retire", lambda root: state.__setitem__("retired", state["retired"] + 1))
    return state


def test_list_has_only_safe_fields_and_states(tmp_path, fake, monkeypatch):
    a = _ws(tmp_path, "a")
    b = _ws(tmp_path, "b")
    _ws(tmp_path, "c")
    monkeypatch.setenv("SECRET_TOKEN", "canary-123")
    fake["running"] += [
        {
            "workspace": str(a),
            "addon": "dashboard",
            "pid": 9,
            "url": "http://127.0.0.1:8421",
            "env": {"PATH": "/x", "TOKEN": "canary-123"},
        },
        {"workspace": str(a), "addon": "automation", "pid": 10},
        {"workspace": str(b), "addon": "dashboard", "pid": 11, "url": "http://evil.example:80"},
    ]
    out = cw.listing()
    text = json.dumps(out)
    assert "canary" not in text and "pid" not in text and "env" not in text
    rows = {r["name"]: r for r in out["workspaces"]}
    assert set(rows) == {"a", "b", "c"}
    keys = {"id", "name", "path", "state", "dashboard_url", "start_with_mac", "protected_folder"}
    assert set(rows["a"]) == keys
    assert (rows["a"]["state"], rows["a"]["dashboard_url"]) == ("running", "http://127.0.0.1:8421")
    assert (rows["b"]["state"], rows["b"]["dashboard_url"]) == (
        "partly",
        None,
    )  # foreign link: never handed on
    assert rows["c"]["state"] == "stopped"
    assert all(r["start_with_mac"] is False for r in rows.values())  # off by default


def test_a_copied_or_replaced_folder_is_not_listed(tmp_path, fake):
    a = _ws(tmp_path, "a")
    (a / ".orch" / ".local-id").unlink()
    addons.put_local_id(a, "f" * 32)  # another folder now sits at that path
    assert cw.listing()["workspaces"] == []


def test_start_is_additive_and_never_retires(tmp_path, fake):
    a = _ws(tmp_path, "a")
    fake["running"].append({"workspace": str(a), "addon": "dashboard", "pid": 9})
    wid = cw.listing()["workspaces"][0]["id"]
    res = cw.start(wid)
    assert res == {"v": 1, "ok": True, "id": wid, "started": ["automation"]}
    assert fake["starts"] == [(str(a), ["automation"], False)]
    assert fake["retired"] == 0
    assert cw.start(wid)["started"] == []  # all running: nothing started again
    assert len(fake["starts"]) == 1


def test_start_unknown_id_and_failure_give_orch_words_only(tmp_path, fake, monkeypatch):
    assert cw.start("../../etc")["error"] == "unknown_workspace"
    a = _ws(tmp_path, "a")
    wid = cw.listing()["workspaces"][0]["id"]
    monkeypatch.setattr(
        services,
        "start",
        lambda root, only=None, envs=None, retire=True: [
            {"addon": "dashboard", "running": False, "error": "token=canary-123 broke"}
        ],
    )
    res = cw.start(wid)
    assert res["error"] == "did_not_start" and "canary" not in json.dumps(res)
    assert str(a) not in res["message"]


def test_switch_and_login_start_once_per_boot(tmp_path, fake, monkeypatch):
    a = _ws(tmp_path, "a")
    _ws(tmp_path, "b")
    ids = {r["name"]: r["id"] for r in cw.listing()["workspaces"]}
    assert cw.switch(ids["a"], True)["start_with_mac"] is True
    assert {r["name"]: r["start_with_mac"] for r in cw.listing()["workspaces"]} == {"a": True, "b": False}
    monkeypatch.setattr(cw, "boot_time", lambda: 1000)
    res = cw.at_login()
    assert res["ok"] and not res["already"]
    assert [s[0] for s in fake["starts"]] == [str(a)]  # only the switched-on one
    assert cw.at_login()["already"] is True  # Companion restarted in the same boot: nothing
    assert len(fake["starts"]) == 1
    monkeypatch.setattr(cw, "boot_time", lambda: 2000)
    fake["running"].clear()
    cw.switch(ids["a"], False)  # off: never stopped, and not started at the next login
    assert cw.at_login()["results"] == []
    assert fake["retired"] == 0


def test_a_moved_folder_loses_its_switch(tmp_path, fake, monkeypatch):
    a = _ws(tmp_path, "a")
    wid = cw.listing()["workspaces"][0]["id"]
    cw.switch(wid, True)
    data = json.loads(cw._path().read_text())
    data["on"][wid] = str(tmp_path / "elsewhere")
    cw._path().write_text(json.dumps(data))
    monkeypatch.setattr(cw, "boot_time", lambda: 5)
    res = cw.at_login()
    assert res["results"][0]["error"] == "moved" and fake["starts"] == []
    assert a.is_dir()


def test_protected_folders(monkeypatch, tmp_path):
    monkeypatch.setattr(cw.Path, "home", lambda: tmp_path)
    assert cw.protected(tmp_path / "Documents" / "w")
    assert cw.protected(tmp_path / "Library" / "Mobile Documents" / "x")
    assert not cw.protected(tmp_path / "work" / "Documents")
    assert not cw.protected(tmp_path / "Documentsx")


def test_cli_answers_json_even_for_a_mistake(tmp_path, fake, capsys):
    args = argparse.Namespace(cmd="workspace", workspace_cmd="companion", action="start", id=None, state=None)
    assert cli_workspace.dispatch(args, tmp_path)
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False and out["message"]


def test_login_start_fails_closed_without_a_boot_time(tmp_path, fake, monkeypatch):
    _ws(tmp_path, "a")
    cw.switch(cw.listing()["workspaces"][0]["id"], True)
    monkeypatch.setattr(cw, "boot_time", lambda: None)
    assert cw.at_login()["error"] == "no_boot"
    assert fake["starts"] == []


def test_a_switch_turned_off_while_waiting_starts_nothing(tmp_path, fake):
    _ws(tmp_path, "a")
    wid = cw.listing()["workspaces"][0]["id"]
    res = cw.start(wid, switched_on_only=True)  # the switch is off (default) when the lock is taken
    assert res["skipped"] == "switched_off" and fake["starts"] == []


def test_any_failure_is_one_fixed_json_line(tmp_path, fake, monkeypatch, capsys):
    _ws(tmp_path, "a")
    wid = cw.listing()["workspaces"][0]["id"]

    def boom(*a, **k):
        raise RuntimeError("secret=canary-123")

    monkeypatch.setattr(services, "start", boom)
    args = argparse.Namespace(cmd="workspace", workspace_cmd="companion", action="start", id=wid, state=None)
    cli_workspace.dispatch(args, tmp_path)
    out = json.loads(capsys.readouterr().out)
    assert out["error"] == "failed" and "canary" not in json.dumps(out)


@pytest.mark.parametrize("argv", [["nonsense"], ["switch", "x" * 32, "maybe"], []])
def test_wrong_words_through_the_real_parser_still_answer_json(tmp_path, fake, argv, capsys):
    from orch import cli

    p = cli.build_parser()
    args = p.parse_args(["workspace", "companion", *argv])
    cli_workspace.dispatch(args, tmp_path)
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False and out["message"]


# ---- the record card: find a ticket, add a meeting transcript, make a ticket ----


@pytest.fixture
def rec_home(tmp_path, monkeypatch):
    home = tmp_path / "companion-home"
    d = home / "recordings" / "rec1"
    d.mkdir(parents=True)
    (d / "t.md").write_text("# Meeting\n\nWe talked about the plan.\n", encoding="utf-8")
    monkeypatch.setenv("ORCH_COMPANION_HOME", str(home))
    return d


def _wid(tmp_path, fake):
    root = _ws(tmp_path, "w")
    return root, cw.listing()["workspaces"][0]["id"]


def test_ticket_list_filters_limits_and_leaks_only_key_and_title(tmp_path, fake, monkeypatch):
    root, wid = _wid(tmp_path, fake)
    monkeypatch.setattr(
        tickets, "agent_tool", lambda: None
    )  # a person finishes it, also inside a helper session
    done = tickets.create(root, "Old finished work", "human:x")
    tickets.create(root, "Plan the offsite " + "x" * 100, "human:x", fields={"note": "canary-note-1"})
    for i in range(32):
        tickets.create(root, f"Filler {i}", "human:x")
    # a finished ticket has its summary first (the summary rule)
    tickets.patch(root, done["id"], None, json.dumps({"summary": "Finished."}), "human:x")
    tickets.patch(root, done["id"], None, json.dumps({"status": "done"}), "human:x")
    out = cw.ticket_list(wid)
    assert out["ok"] and len(out["tickets"]) == 30
    assert all(set(r) == {"key", "title"} for r in out["tickets"])
    assert "canary" not in json.dumps(out) and "Old finished" not in json.dumps(out)
    hit = cw.ticket_list(wid, "OFFSITE")["tickets"]
    assert len(hit) == 1 and len(hit[0]["title"]) == 80
    assert hit[0]["key"] in [r["key"] for r in cw.ticket_list(wid, hit[0]["key"].lower())["tickets"]]
    assert cw.ticket_list(wid, "canary-note-1")["tickets"] == []  # only title and key are searched
    assert cw.ticket_list("f" * 32)["error"] == "unknown_workspace"


def test_deliver_happy_path_and_again_changes_nothing(tmp_path, fake, rec_home):
    root, wid = _wid(tmp_path, fake)
    t = tickets.create(root, "Weekly", "human:x")
    res = cw.deliver(wid, t["key"], str(rec_home / "t.md"), "rec1")
    assert res["ok"] and res["already"] is False
    saved = tickets.artifacts_dir(root, t["id"]) / "meeting-rec1.md"
    assert saved.read_text(encoding="utf-8").startswith("# Meeting")
    lines = [h["text"] for h in tickets.load(root, t["id"])["history"]]
    assert "Meeting transcript added by orch Companion" in lines
    rev = tickets.load(root, t["id"])["revision"]
    again = cw.deliver(wid, t["key"], str(rec_home / "t.md"), "rec1")
    assert again["ok"] and again["already"] is True
    assert tickets.load(root, t["id"])["revision"] == rev


def test_deliver_refuses_outside_link_big_secret_and_unknown(tmp_path, fake, rec_home):
    root, wid = _wid(tmp_path, fake)
    t = tickets.create(root, "Weekly", "human:x")
    key = t["key"]
    outside = tmp_path / "outside.md"
    outside.write_text("hello", encoding="utf-8")
    assert cw.deliver(wid, key, str(outside), "rec1")["error"] == "bad_file"
    assert (
        cw.deliver(wid, key, str(rec_home / ".." / ".." / ".." / "outside.md"), "rec1")["error"] == "bad_file"
    )
    (rec_home / "link.md").symlink_to(outside)
    assert cw.deliver(wid, key, str(rec_home / "link.md"), "rec1")["error"] == "bad_file"
    (rec_home / "big.md").write_bytes(b"a" * (2 * 1024 * 1024 + 1))
    assert cw.deliver(wid, key, str(rec_home / "big.md"), "rec1")["error"] == "too_big"
    (rec_home / "key.md").write_text("-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----\n")
    res = cw.deliver(wid, key, str(rec_home / "key.md"), "rec1")
    assert res["error"] == "refused" and "PRIVATE" not in json.dumps(res)
    assert cw.deliver(wid, "ORCH-9999", str(rec_home / "t.md"), "rec1")["error"] == "unknown_ticket"
    assert cw.deliver(wid, key, str(rec_home / "t.md"), "../x")["error"] == "bad_recording"
    assert not (tickets.artifacts_dir(root, t["id"]) / "meeting-rec1.md").exists()


def test_new_ticket_is_idempotent_per_recording_and_checks_the_title(tmp_path, fake):
    root, wid = _wid(tmp_path, fake)
    res = cw.new_ticket(wid, "  Follow up with the client  ", "recA")
    assert res["ok"] and res["already"] is False and res["key"]
    t = tickets.load(root, tickets.resolve(root, res["key"]))
    assert t["title"] == "Follow up with the client"
    assert t["history"][0]["by"] == "human:companion"
    again = cw.new_ticket(wid, "A different title", "recA")
    assert again["key"] == res["key"] and again["already"] is True
    assert cw.new_ticket(wid, "Follow up with the client", "recB")["key"] != res["key"]
    assert len(tickets.list_all(root)) == 2
    for bad in ("ab", "  ", "\u00a0 a \u00a0", "bad\x07title"):
        assert cw.new_ticket(wid, bad, "recC")["error"] == "bad_title"


def test_new_ticket_takes_the_title_companion_builds_from_a_calendar_name(tmp_path, fake):
    """Companion sends "<calendar title up to 120> <date>" and never cuts it: a long title, or one with a
    no-break space (French "Point : budget"), was refused on every try, so the meeting never got a ticket."""
    root, wid = _wid(tmp_path, fake)
    long_title = "Quartalsplanung " * 7 + "23 Dec 2026 14:00"  # 129 characters
    res = cw.new_ticket(wid, long_title, "recL")
    assert res.get("ok"), res
    title = tickets.load(root, tickets.resolve(root, res["key"]))["title"]
    assert len(title) <= 120 and title.startswith("Quartalsplanung Quartalsplanung") and title.endswith("…")
    odd = "Point\u00a0: budget\u202f2027 23 Dec 2026 14:00"
    res = cw.new_ticket(wid, odd, "recN")
    assert res.get("ok"), res
    assert (
        tickets.load(root, tickets.resolve(root, res["key"]))["title"]
        == "Point : budget 2027 23 Dec 2026 14:00"
    )
    assert cw.new_ticket(wid, odd, "recN")["already"] is True


def test_new_ticket_made_again_when_the_ticket_is_gone(tmp_path, fake, monkeypatch):
    root, wid = _wid(tmp_path, fake)
    first = cw.new_ticket(wid, "Something to do", "recA")
    monkeypatch.setattr(cw, "_ticket_id", lambda r, k: None)
    assert cw.new_ticket(wid, "Something to do", "recA")["already"] is False
    assert first["ok"]


def test_cli_new_actions_through_the_real_parser(tmp_path, fake, rec_home, capsys):
    from orch import cli

    root, wid = _wid(tmp_path, fake)
    p = cli.build_parser()

    def run(*argv):
        cli_workspace.dispatch(p.parse_args(["workspace", "companion", *argv]), tmp_path)
        return json.loads(capsys.readouterr().out)

    made = run("new-ticket", wid, "--title", "From the card", "--recording", "rec1")
    assert made["ok"]
    assert run("tickets", wid, "--q", "card")["tickets"][0]["key"] == made["key"]
    out = run(
        "deliver", wid, "--ticket", made["key"], "--file", str(rec_home / "t.md"), "--recording", "rec1"
    )
    assert out["ok"] and out["already"] is False
    assert run("deliver", wid)["ok"] is False  # missing words: still one JSON answer


# ---- the other computer: remotes and send over the relay (fakes, no network) ----


@pytest.fixture
def relay_fake(monkeypatch):
    from orch import msgtrust, relay

    st = {"on": True, "sent": [], "sent_flag": True, "fail": False}
    peers = [
        {"id": "ws_aaaaaaaaaa", "name": "develop Mac", "kind": "workspace", "state": "accepted"},
        {"id": "ws_bbbbbbbbbb", "name": "Withdrawn one", "kind": "workspace", "state": "withdrawn"},
        {"id": "ph_cccccccccc", "name": "My phone", "kind": "phone", "state": "accepted"},
        {"id": "ws_dddddddddd", "name": "Twin", "kind": "workspace", "state": "accepted"},
        {"id": "ws_eeeeeeeeee", "name": "Twin", "kind": "workspace", "state": "not_accepted"},
    ]
    for p in peers:
        p.update(fingerprint="SECRET-FP", relay_name=p["name"], held=0)

    def cfg(root):
        if not st["on"]:
            raise Refused("not connected")
        return {"workspace": "ws_zzzzzzzzzz", "url": "https://secret.example", "token": "tok"}

    def read_dir(root):
        return {"workspaces": [{"id": p["id"]} for p in peers if p["kind"] == "workspace"]}

    def send_file(root, target, path, text, ticket=None, reply_to=None, mid=None):
        if st["fail"]:
            raise Refused("relay said: internal detail 10.0.0.1")
        st["sent"].append((target, path.name, path.read_bytes(), text, mid))
        return {"id": mid, "sent": st["sent_flag"]}

    monkeypatch.setattr(relay, "_cfg", cfg)
    monkeypatch.setattr(relay, "_read_dir", read_dir)
    monkeypatch.setattr(relay, "send_file", send_file)
    monkeypatch.setattr(msgtrust, "contacts", lambda root: peers)
    return st


def test_remotes_empty_when_the_relay_is_off(tmp_path, fake, relay_fake):
    _, wid = _wid(tmp_path, fake)
    relay_fake["on"] = False
    assert cw.remotes(wid) == {"v": 1, "ok": True, "remotes": []}
    assert cw.remotes("f" * 32)["error"] == "unknown_workspace"


def test_remotes_are_names_of_workspaces_only(tmp_path, fake, relay_fake):
    _, wid = _wid(tmp_path, fake)
    out = cw.remotes(wid)
    assert out == {"v": 1, "ok": True, "remotes": [{"name": "develop Mac"}]}
    text = json.dumps(out)
    assert "ws_" not in text and "SECRET" not in text and "phone" not in text and "Twin" not in text


def test_send_happy_path_hands_the_file_to_the_relay_and_is_idempotent(tmp_path, fake, rec_home, relay_fake):
    _, wid = _wid(tmp_path, fake)
    res = cw.send(wid, "develop Mac", str(rec_home / "t.md"), "rec1")
    assert res == {"v": 1, "ok": True, "to": "develop Mac", "already": False, "queued": False}
    (target, name, data, text, mid) = relay_fake["sent"][0]
    assert (target, name) == ("ws_aaaaaaaaaa", "meeting-rec1.md")
    assert data.startswith(b"# Meeting") and "meeting-rec1.md" in text and mid.startswith("m_")
    again = cw.send(wid, "develop Mac", str(rec_home / "t.md"), "rec1")
    assert again["ok"] and again["already"] is True and len(relay_fake["sent"]) == 1


def test_send_kept_in_the_outbox_says_queued(tmp_path, fake, rec_home, relay_fake):
    _, wid = _wid(tmp_path, fake)
    relay_fake["sent_flag"] = False
    res = cw.send(wid, "develop Mac", str(rec_home / "t.md"), "rec1")
    assert res["ok"] and res["queued"] is True


def test_send_refusals(tmp_path, fake, rec_home, relay_fake):
    _, wid = _wid(tmp_path, fake)
    f = str(rec_home / "t.md")
    assert cw.send(wid, "Nobody", f, "rec1")["error"] == "unknown_remote"
    assert cw.send(wid, "Twin", f, "rec1")["error"] == "unknown_remote"  # two with one name: not offered
    assert cw.send(wid, "My phone", f, "rec1")["error"] == "unknown_remote"
    assert cw.send(wid, "develop Mac", f, "../x")["error"] == "bad_recording"
    outside = tmp_path / "outside.md"
    outside.write_text("hello", encoding="utf-8")
    assert cw.send(wid, "develop Mac", str(outside), "rec1")["error"] == "bad_file"
    (rec_home / "link.md").symlink_to(outside)
    assert cw.send(wid, "develop Mac", str(rec_home / "link.md"), "rec1")["error"] == "bad_file"
    (rec_home / "big.md").write_bytes(b"a" * (2 * 1024 * 1024 + 1))
    assert cw.send(wid, "develop Mac", str(rec_home / "big.md"), "rec1")["error"] == "too_big"
    (rec_home / "key.md").write_text("-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----\n")
    res = cw.send(wid, "develop Mac", str(rec_home / "key.md"), "rec1")
    assert res["error"] == "refused" and "PRIVATE" not in json.dumps(res)
    assert relay_fake["sent"] == []
    relay_fake["on"] = False
    assert cw.send(wid, "develop Mac", f, "rec1")["error"] == "relay_off"


def test_send_relay_failure_is_one_fixed_line_and_not_recorded(tmp_path, fake, rec_home, relay_fake):
    _, wid = _wid(tmp_path, fake)
    relay_fake["fail"] = True
    res = cw.send(wid, "develop Mac", str(rec_home / "t.md"), "rec1")
    assert res["error"] == "failed" and "10.0.0.1" not in json.dumps(res)
    relay_fake["fail"] = False
    assert cw.send(wid, "develop Mac", str(rec_home / "t.md"), "rec1")["already"] is False


def test_new_ticket_and_send_records_keep_each_other(tmp_path, fake, rec_home, relay_fake):
    _, wid = _wid(tmp_path, fake)
    cw.send(wid, "develop Mac", str(rec_home / "t.md"), "rec1")
    key = cw.new_ticket(wid, "Follow up please", "rec1")["key"]
    assert cw.new_ticket(wid, "Other", "rec1")["key"] == key
    assert cw.send(wid, "develop Mac", str(rec_home / "t.md"), "rec1")["already"] is True


def test_cli_remotes_and_send_through_the_real_parser(tmp_path, fake, rec_home, relay_fake, capsys):
    from orch import cli

    _, wid = _wid(tmp_path, fake)
    p = cli.build_parser()

    def run(*argv):
        cli_workspace.dispatch(p.parse_args(["workspace", "companion", *argv]), tmp_path)
        return json.loads(capsys.readouterr().out)

    assert run("remotes", wid)["remotes"] == [{"name": "develop Mac"}]
    out = run("send", wid, "--to", "develop Mac", "--file", str(rec_home / "t.md"), "--recording", "rec1")
    assert out["ok"] and out["to"] == "develop Mac"
    assert run("send", wid)["ok"] is False


def test_deliver_refuses_a_linked_recording_folder(tmp_path, fake, rec_home):
    """Outside review: a linked recordings/<id> would make an outside folder the trusted one."""
    root, wid = _wid(tmp_path, fake)
    key = tickets.create(root, "Weekly", "human:t")["key"]
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "t.md").write_text("# not a recording\n", encoding="utf-8")
    (rec_home.parent / "rec9").symlink_to(outside)
    res = cw.deliver(wid, key, str(rec_home.parent / "rec9" / "t.md"), "rec9")
    assert res["ok"] is False and res["error"] == "bad_file"
    (rec_home / "deep").mkdir()
    (rec_home / "deep" / "t.md").write_text("# deeper\n", encoding="utf-8")
    assert cw.deliver(wid, key, str(rec_home / "deep" / "t.md"), "rec1")["error"] == "bad_file"


def test_new_ticket_after_a_stop_between_making_and_writing_down_takes_that_ticket(
    tmp_path, fake, monkeypatch
):
    """Outside review: a stop after tickets.create, before the record is written, makes no second ticket."""
    root, wid = _wid(tmp_path, fake)
    real = cw._save_delivered
    calls = []

    def stop_after_pending(made, part="tickets"):
        calls.append(dict(made))
        if len(calls) == 2:  # the save that would record the new key
            raise OSError("disk full")
        real(made, part)

    monkeypatch.setattr(cw, "_save_delivered", stop_after_pending)
    with pytest.raises(OSError):
        cw.new_ticket(wid, "Call with the client", "recP")
    monkeypatch.setattr(cw, "_save_delivered", real)
    again = cw.new_ticket(wid, "Call with the client", "recP")
    assert again["ok"] and again["already"] is True
    assert len(tickets.list_all(root)) == 1
