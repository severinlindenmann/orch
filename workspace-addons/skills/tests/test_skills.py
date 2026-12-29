"""Skills add-on: what helpers get here, and Turn off / Turn on for this workspace only."""

import json
from pathlib import Path

import pytest

from orch_skills import cli, jsonswitch, model, switches, tools

SETTINGS = Path(".claude/settings.local.json")


def _item(data, kind, name):
    return next(i for i in data[kind] if i["name"] == name)


def _settings(root):
    return json.loads((root / ".claude/settings.local.json").read_text())


def test_lists_every_kind_and_place(ws):
    data = model.build(ws)
    assert data["schema"] == "orch.skills-page/1" and data["tools"] == ["Claude"]
    where = {i["name"]: i["where"] for i in data["skills"]}
    assert where == {
        "orch": "orch",
        "orch-hello": "orch",
        "release-walk": "workspace",
        "github": "admin",
        "status-page": "mine",
    }
    assert _item(data, "skills", "orch")["locked"] and not _item(data, "skills", "orch")["can_off"]
    names = [i["name"] for i in data["instructions"]]
    assert names[:2] == ["Your rules for every project", "AGENTS.md"] and "orch blocks" not in names[:2]
    assert all(len(i["id"]) <= 200 for k in ("skills", "instructions") for i in data[k])


def test_needs_a_look(ws):
    data = model.build(ws)
    assert "Has no real description" in _item(data, "skills", "orch-hello")["problems"]
    assert _item(data, "skills", "github")["problems"] == []


def test_needs_a_look_from_the_header_fields(ws):
    pytest.importorskip("orch.skillmeta")  # the one header reader (ORCH-532); without it only the description
    data = model.build(ws)
    assert "Retired, but helpers still see it" in _item(data, "skills", "status-page")["problems"]
    assert (
        "Not ready here: a program it needs is not installed (no-such-program-834)"
        in _item(data, "skills", "release-walk")["problems"]
    )
    assert _item(data, "skills", "github")["problems"] == []


def test_an_unreadable_header_says_why(ws):
    """Report r-1127-0540-ws: a long description with an unquoted ': ' showed as 'Has no real description'."""
    pytest.importorskip("orch.skillmeta")
    folder = ws / ".agents/skills/docs-page"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(
        "---\nname: docs-page\ndescription: Write a page of the docs: how orch works, in pictures.\n---\n# Docs\n"
    )
    problems = _item(model.build(ws), "skills", "docs-page")["problems"]
    assert "Has no real description" not in problems
    assert any(p.startswith("orch cannot read its header.") and "colon" in p for p in problems)


def test_every_problem_has_a_plain_sentence_and_a_fix(ws):
    """ORCH-3741: the row said 'Line 3: a value with a colon ...' and '(pass-cli)' with nothing to do. Each problem now
    has a plain sentence for the row, how to fix it, and orch's own words for the panel's Details."""
    pytest.importorskip("orch.skillmeta")
    folder = ws / ".agents/skills/docs-page"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(
        "---\nname: docs-page\ndescription: Write a page of the docs: how orch works, in pictures.\n---\n# Docs\n"
    )
    data = model.build(ws)
    broken = [i for k in ("skills", "services") for i in data[k] if i["problems"]]
    assert {i["name"] for i in broken} >= {"docs-page", "release-walk", "status-page", "orch-hello"}
    for it in broken:
        assert [x["detail"] for x in it["looks"]] == it["problems"]
        for look in it["looks"]:
            assert look["say"].endswith(".") and look["fix"]
            assert not any(w in look["say"] for w in (":", "(", "YAML", "header"))  # no parser words, no program
    walk = _item(data, "skills", "release-walk")["looks"][0]
    assert walk["say"] == "It needs a program that is not installed on this computer."
    assert "no-such-program-834" in walk["fix"] and "turn it off here" in walk["fix"]
    assert _item(data, "skills", "docs-page")["looks"][0]["say"].startswith("orch cannot read the top of its file")
    assert _item(data, "skills", "github")["looks"] == []
    # the fix fits who can change the file: this workspace's skill opens in Edit, orch's own comes with an update
    docs, hello = _item(data, "skills", "docs-page"), _item(data, "skills", "orch-hello")
    assert (docs["where"], hello["where"]) == ("workspace", "orch")
    assert docs["looks"][0]["fix"].startswith("Open Edit and fix the lines at the top")
    assert "orch update" in hello["looks"][0]["fix"] and "its file" not in hello["looks"][0]["fix"]


def test_a_skill_in_the_workspace_and_on_this_computer_says_it_has_a_second_copy(ws, tmp_path):
    from conftest import _skill

    home = tmp_path / "home"
    _skill(home / ".claude/skills/release-walk", "release-walk", "Another release pass on this computer only.")
    data = model.build(ws)
    rows = [i for i in data["skills"] if i["name"] == "release-walk"]
    assert {r["where"] for r in rows} == {"workspace", "mine"}
    by = {r["where"]: r for r in rows}
    assert by["workspace"]["copy"] == "A different copy is also on your computer"
    assert by["mine"]["copy"] == "A different copy is also in this workspace"
    assert "Keep one" in by["mine"]["copy_hint"]
    assert by["mine"]["copy_row"] == "Helpers can get both: open it to keep one."
    assert "copy" not in _item(data, "skills", "github")
    assert all("_folder" not in i for i in data["skills"])
    json.dumps(data)  # nothing internal left in the answer


def test_the_same_text_in_both_places_says_same_skill(ws, tmp_path):
    import shutil

    shutil.copytree(ws / ".agents/skills/release-walk", tmp_path / "home/.claude/skills/release-walk")
    rows = [i for i in model.build(ws)["skills"] if i["name"] == "release-walk"]
    assert {r["copy"] for r in rows} == {"Same skill also on your computer", "Same skill also in this workspace"}
    (tmp_path / "home/.claude/skills/release-walk/run.sh").write_text("echo other\n")  # a file only one copy has
    rows = [i for i in model.build(ws)["skills"] if i["name"] == "release-walk"]
    assert {r["copy"] for r in rows} == {
        "A different copy is also on your computer",
        "A different copy is also in this workspace",
    }


def test_off_and_on_for_an_orch_skill_unlinks_and_relinks(ws):
    res = model.turn(ws, "skill:orch:orch-hello", on=False)
    assert res["changed"] and not res["item"]["on"]
    assert not (ws / ".agents/skills/orch-hello").exists() and not (ws / ".claude/skills/orch-hello").exists()
    assert (ws / ".orch/harness/skills/orch-hello/SKILL.md").is_file()  # nothing deleted
    assert model.turn(ws, "skill:orch:orch-hello", on=False)["changed"] is False
    assert model.turn(ws, "skill:orch:orch-hello", on=True)["changed"]
    assert (ws / ".agents/skills/orch-hello").exists()


def test_the_core_skill_stays_on(ws):
    with pytest.raises(switches.Refused, match="always on"):
        model.turn(ws, "skill:orch:orch", on=False)


def test_a_workspace_skill_uses_claude_settings_and_keeps_other_settings(ws):
    (ws / ".claude").mkdir(exist_ok=True)
    (ws / ".claude/settings.local.json").write_text(
        json.dumps({"hooks": {"SessionStart": []}, "skillOverrides": {"x": "on"}})
    )
    res = model.turn(ws, "skill:workspace:release-walk", on=False)
    assert res["changed"] and res["item"]["tools"] == {"Claude": "off"} and "note" not in res["item"]
    s = _settings(ws)
    assert s["skillOverrides"] == {"x": "on", "release-walk": "off"} and s["hooks"] == {"SessionStart": []}
    assert (ws / ".agents/skills/release-walk/SKILL.md").is_file()  # nothing moved
    model.turn(ws, "skill:workspace:release-walk", on=True)
    assert _settings(ws) == {"hooks": {"SessionStart": []}, "skillOverrides": {"x": "on"}}


def test_a_line_written_by_hand_is_left_alone(ws):
    (ws / ".claude").mkdir(exist_ok=True)
    (ws / ".claude/settings.local.json").write_text(json.dumps({"skillOverrides": {"status-page": "off"}}))
    it = _item(model.build(ws), "skills", "status-page")
    assert not it["on"] and it["locked"].startswith("Turned off by hand")
    with pytest.raises(switches.Refused, match="by hand"):
        model.turn(ws, "skill:mine:status-page", on=True)
    assert _settings(ws) == {"skillOverrides": {"status-page": "off"}}


def test_global_rules_off_through_claude_md_excludes(ws):
    res = model.turn(ws, "instructions:mine:CLAUDE.md", on=False)
    assert res["changed"] and _settings(ws)["claudeMdExcludes"] == [str(ws.parent / "home/.claude/CLAUDE.md")]
    model.turn(ws, "instructions:mine:CLAUDE.md", on=True)
    assert "claudeMdExcludes" not in _settings(ws)


def test_workspace_rules_cannot_be_turned_off(ws):
    with pytest.raises(switches.Refused, match="always read"):
        model.turn(ws, "instructions:workspace:AGENTS.md", on=False)


def test_a_service_off_is_a_deny_rule(ws, monkeypatch):
    from orch import inventory

    conns = [
        {
            "name": "playwright",
            "source": "workspace",
            "command": "npx",
            "host": None,
            "state": "ready",
            "shadowed": False,
        }
    ]
    monkeypatch.setattr(inventory, "connections", lambda root, **kw: (conns, {}))
    res = model.turn(ws, "service:workspace:playwright", on=False)
    assert res["changed"] and _settings(ws)["permissions"]["deny"] == ["mcp__playwright__*"]
    model.turn(ws, "service:workspace:playwright", on=True)
    assert "permissions" not in _settings(ws)


def test_broken_settings_are_not_overwritten(ws):
    (ws / ".claude").mkdir(exist_ok=True)
    (ws / ".claude/settings.local.json").write_text("{broken")
    with pytest.raises(switches.Refused, match="not readable JSON"):
        model.turn(ws, "skill:workspace:release-walk", on=False)
    assert (ws / ".claude/settings.local.json").read_text() == "{broken"


def test_a_gone_item_is_refused(ws):
    with pytest.raises(switches.Refused, match="not here any more"):
        model.turn(ws, "skill:workspace:nothing-here", on=False)


def test_codex_still_sees_a_workspace_skill(ws, monkeypatch):
    from orch import adapters

    found = [{"name": n, "label": n.title(), "found": True, "version": None} for n in ("claude", "codex")]
    monkeypatch.setattr(adapters, "detect", lambda **_: found)
    it = model.turn(ws, "skill:workspace:release-walk", on=False)["item"]
    assert it["tools"] == {"Claude": "off", "Codex": "on"} and it["note"] == "Codex still sees it"
    hello = model.turn(ws, "skill:orch:orch-hello", on=False)["item"]
    assert hello["tools"] == {"Claude": "off", "Codex": "off"} and "note" not in hello  # orch's link reaches both


def test_service_entry_names_from_the_tool_data():
    spec = tools.all_tools()["claude"]["switches"]["service"]
    assert jsonswitch.render(spec, "claude.ai Gmail") == "mcp__claude_ai_Gmail__*"
    assert jsonswitch.render(spec, "my-server") == "mcp__my-server__*"


def test_cli_act_list_and_history(ws, capsys):
    assert cli.main(["--dir", str(ws), "act", "off", "skill:orch:orch-hello", "--by", "human:Anna", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["changed"] and not out["item"]["on"]
    assert cli.main(["--dir", str(ws), "history", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)["history"]
    assert rows[0]["who"] == "human:Anna" and rows[0]["what"] == "off" and rows[0]["name"] == "orch-hello"
    assert cli.main(["--dir", str(ws), "list"]) == 0
    assert "skill:orch:orch-hello  off" in capsys.readouterr().out


@pytest.mark.parametrize(
    "verb,target",
    [("rm", "skill:orch:orch-hello"), ("off", "skill:orch:../x"), ("off", "--dir=/tmp"), ("off", "x" * 300)],
)
def test_cli_act_refuses_other_shapes(ws, capsys, verb, target):
    assert cli.main(["--dir", str(ws), "act", verb, "--json", "--", target]) == 2
    assert "error" in json.loads(capsys.readouterr().out)


def test_page_server_answers_with_the_model(ws):
    import threading
    import urllib.request

    from orch_skills import server

    srv = server.make_server(ws, 0, nonce="", vouch=lambda: ("person-word", None))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        port = srv.server_address[1]
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/page", headers={"Host": f"127.0.0.1:{port}", "X-Orch-Person": "person-word"}
        )
        with urllib.request.urlopen(req, timeout=5) as r:
            body = json.loads(r.read())
        assert body["schema"] == "orch.skills-page/1" and body["skills"]
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as r:
            assert b"skills.js" in r.read()
    finally:
        srv.shutdown()


def _status(port, path, headers):
    import http.client

    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        c.request("GET", path, headers=headers)
        r = c.getresponse()
        return r.status, r.read()
    finally:
        c.close()


def test_page_server_data_needs_the_sign_in_not_the_host(ws):
    """R4.1a (ORCH-3874): the sign-in (the dashboard's vouch) is the only check for the data. This computer's own
    address without it is refused; with it another host name (a proxy, another computer) is let in."""
    import threading

    from orch_skills import server

    srv = server.make_server(ws, 0, nonce="", vouch=lambda: ("person-word", "reader-word"))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        port = srv.server_address[1]
        local = {"Host": f"127.0.0.1:{port}"}
        other = {"Host": "orch.example.net:8443"}
        st, body = _status(port, "/api/page", local)
        assert st == 403 and body.startswith(b"Sign in to ")
        assert _status(port, "/api/page", {**local, "X-Orch-Person": "wrong-word"})[0] == 403
        assert _status(port, "/api/page", {**local, "X-Orch-Reader": ""})[0] == 403
        assert _status(port, "/api/page", other)[0] == 403
        for word in ({"X-Orch-Person": "person-word"}, {"X-Orch-Reader": "reader-word"}):
            st, body = _status(port, "/api/page", {**other, **word})
            assert st == 200 and json.loads(body)["schema"] == "orch.skills-page/1"
            assert _status(port, "/api/page", {**local, **word})[0] == 200
        # each word only in its own header
        assert _status(port, "/api/page", {**other, "X-Orch-Person": "reader-word"})[0] == 403
        assert _status(port, "/api/page", {**other, "X-Orch-Reader": "person-word"})[0] == 403
        # a cross-site page still cannot read the data, signed in or not (the browser fence)
        assert (
            _status(port, "/api/page", {**other, "X-Orch-Reader": "reader-word", "Sec-Fetch-Site": "cross-site"})[0]
            == 403
        )
        # the page shell opens without the sign-in (its data asks for it)
        assert _status(port, "/", local)[0] == 200
        assert _status(port, "/", {**other, "X-Orch-Person": "person-word"})[0] == 200
    finally:
        srv.shutdown()
        srv.server_close()


def test_page_server_without_vouch_keys_lets_nobody_read(ws):
    import threading

    from orch_skills import server

    srv = server.make_server(ws, 0, nonce="", vouch=lambda: (None, None))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        port = srv.server_address[1]
        assert _status(port, "/api/page", {"Host": f"127.0.0.1:{port}", "X-Orch-Person": "anything"})[0] == 403
    finally:
        srv.shutdown()
        srv.server_close()


def test_page_server_takes_the_dashboards_real_words(tmp_path, monkeypatch):
    """The real keys of orch.pagesession, as the dashboard's proxy sends them (no stand-in)."""
    import threading

    from orch import addons
    from orch import home as home_mod
    from orch.pagesession import read_vouch_key, vouch_key

    from orch_skills import server

    acct = tmp_path / "acct"
    root = acct / ".orch-test" / "ws"
    (root / ".orch").mkdir(parents=True)
    (acct / ".orch-test" / "home").mkdir()
    monkeypatch.setattr(addons, "real_home", lambda: acct)
    monkeypatch.setenv("ORCH_HOME", str(acct / ".orch-test" / "home"))
    monkeypatch.setattr(home_mod, "install_kind", lambda: "test")
    person, reader = vouch_key(root, create=True), read_vouch_key(root)
    assert person and reader
    srv = server.make_server(root, 0, gather=lambda _root: {"schema": "orch.skills-page/1"}, nonce="")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        port = srv.server_address[1]
        other = {"Host": "orch.example.net"}
        assert _status(port, "/api/page", {**other, "X-Orch-Person": person})[0] == 200
        assert _status(port, "/api/page", {**other, "X-Orch-Reader": reader})[0] == 200
        assert _status(port, "/api/page", {"Host": f"127.0.0.1:{port}"})[0] == 403
    finally:
        srv.shutdown()
        srv.server_close()


def test_the_manifest_is_valid():
    from pathlib import Path

    from orch import addons

    m = addons.parse_manifest(Path(__file__).parents[1] / "src/orch_skills/orch-addon.toml")
    assert m["name"] == "skills" and m["background"] is True


def test_a_helper_cannot_turn_things_off(ws, monkeypatch, capsys):
    monkeypatch.setenv("ORCH_RUN", "1")
    assert cli.main(["--dir", str(ws), "off", "skill:orch:orch-hello", "--by", "human:Anna", "--json"]) == 2
    assert "Only a person" in json.loads(capsys.readouterr().out)["error"]
    monkeypatch.delenv("ORCH_RUN")
    assert (
        cli.main(["--dir", str(ws), "act", "off", "--by", "agent:claude", "--json", "--", "skill:orch:orch-hello"]) == 2
    )


def test_a_linked_claude_folder_is_refused(ws, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (ws / ".claude").symlink_to(outside) if not (ws / ".claude").exists() else None
    if not (ws / ".claude").is_symlink():
        import shutil

        shutil.rmtree(ws / ".claude")
        (ws / ".claude").symlink_to(outside)
    with pytest.raises(switches.Refused, match="is a link"):
        model.turn(ws, "skill:workspace:release-walk", on=False)
    assert list(outside.iterdir()) == []


def test_a_recorded_line_that_is_gone_is_forgotten(ws, monkeypatch):
    from orch import inventory

    conns = [{"name": "pw", "source": "workspace", "command": "npx", "host": None, "state": "ready", "shadowed": False}]
    monkeypatch.setattr(inventory, "connections", lambda root, **kw: (conns, {}))
    model.turn(ws, "service:workspace:pw", on=False)
    (ws / ".claude/settings.local.json").write_text("{}")  # removed by hand
    model.turn(ws, "skill:workspace:release-walk", on=False)  # any change forgets the stale record
    (ws / ".claude/settings.local.json").write_text(
        json.dumps({"permissions": {"deny": ["mcp__pw__*"]}, "skillOverrides": {"release-walk": "off"}})
    )
    with pytest.raises(switches.Refused, match="by hand"):
        model.turn(ws, "service:workspace:pw", on=True)


def test_a_change_by_someone_else_wins(ws):
    (ws / ".claude").mkdir(exist_ok=True)
    path = ws / ".claude/settings.local.json"
    path.write_text("{}")
    with pytest.raises(switches.Refused, match="changed by someone else"):
        switches._write(ws, SETTINGS, {"a": 1}, expect=b"{ }")
    assert path.read_text() == "{}"


def test_a_refused_save_takes_the_record_back(ws, monkeypatch):
    real = switches._write

    def refuse_settings(root, rel, doc, expect=True):
        if rel == SETTINGS:
            raise switches.Refused("changed by someone else just now. Try again.")
        return real(root, rel, doc, expect)

    monkeypatch.setattr(switches, "_write", refuse_settings)
    with pytest.raises(switches.Refused):
        model.turn(ws, "skill:workspace:release-walk", on=False)
    assert switches.owned(ws, "claude", "skill") == []


def test_a_relay_copy_with_its_file_cannot_be_turned_off(ws, tmp_path):
    from conftest import _skill
    from orch import harness, skills

    skills.install_skill(
        ws, "orch-relay", _skill(tmp_path / "s" / "orch-relay", "orch-relay", "Reach other workspaces.")
    )
    link = ws / ".agents/skills/orch-relay"
    if link.is_symlink():
        link.unlink()
    link.mkdir(exist_ok=True)
    (link / harness.COPY_MARK).write_text("")
    (link / "workspaces.json").write_text("{}")
    it = _item(model.build(ws), "skills", "orch-relay")
    assert it["on"] and not it["can_off"] and "copy" in it["locked"]


def test_the_first_previews_record_stays_orchs(ws):
    """A workspace that used the first Preview (orch.skills-owned/1, Claude Code only) keeps what orch wrote as
    orch's: those lines are not shown as turned off by hand."""
    rec = ws / ".orch" / "addons" / "skills" / "owned.json"
    rec.parent.mkdir(parents=True, exist_ok=True)
    for doc in (
        {"schema": "orch.skills-owned/1", "skills": ["a"], "deny": ["mcp__x__*"], "rules": ["/h/CLAUDE.md"]},
        {
            "schema": "orch.skills-owned/1",
            "skillOverrides": ["a"],
            "deny": ["mcp__x__*"],
            "claudeMdExcludes": ["/h/CLAUDE.md"],
        },
    ):
        rec.write_text(json.dumps(doc), encoding="utf-8")
        assert switches.owned(ws, "claude", "skill") == ["a"]
        assert switches.owned(ws, "claude", "service") == ["mcp__x__*"]
        assert switches.owned(ws, "claude", "rules") == ["/h/CLAUDE.md"]
    rec.write_text(json.dumps({"schema": "orch.skills-owned/1", "skills": [1, None]}), encoding="utf-8")
    assert switches.owned(ws, "claude", "skill") == []


# ---------------------------------------------------------------- ORCH-3853: Notepad files, style kept, no tracebacks


def test_a_settings_file_saved_by_notepad_is_switched_and_keeps_its_style(ws):
    """A byte order mark, CRLF line ends and 4-space indent stay: one switch is a small change, not a whole file."""
    (ws / ".claude").mkdir(exist_ok=True)
    raw = json.dumps({"hooks": {"SessionStart": []}}, indent=4).replace("\n", "\r\n")
    (ws / SETTINGS).write_bytes(("﻿" + raw + "\r\n").encode("utf-8"))
    assert model.turn(ws, "skill:workspace:release-walk", on=False)["changed"]
    got = (ws / SETTINGS).read_bytes()
    assert got.startswith("﻿".encode()) and got.endswith(b"}\r\n") and b"\n" not in got.replace(b"\r\n", b"")
    assert b'\r\n    "hooks": {' in got and b'\r\n        "release-walk": "off"' in got
    assert json.loads(got.decode("utf-8-sig"))["skillOverrides"] == {"release-walk": "off"}


@pytest.mark.parametrize(
    "before,indent",
    [
        ('{\n\t"a": 1\n}\n', '\n\t"skillOverrides"'),
        ('{"a": 1}', '"skillOverrides"'),
        ('{\n  "a": 1\n}', '\n  "skillOverrides"'),
        ("{}\n", '\n  "skillOverrides"'),
    ],
)
def test_a_switch_keeps_tabs_one_line_and_no_end_newline(ws, before, indent):
    (ws / ".claude").mkdir(exist_ok=True)
    (ws / SETTINGS).write_text(before, newline="")
    model.turn(ws, "skill:workspace:release-walk", on=False)
    got = (ws / SETTINGS).read_bytes().decode()
    assert indent in got and got.endswith("\n") == before.endswith("\n") and "\r" not in got


def test_switches_json_text_of_a_new_file_is_two_spaces():
    assert switches._json_text({"a": 1}) == '{\n  "a": 1\n}\n'


def test_toml_and_shared_files_with_a_byte_order_mark_are_read(ws):
    from orch_skills import shared, tomlswitch

    assert tomlswitch._strict("﻿[mcp_servers.x]\nenabled = false\n") == {"mcp_servers": {"x": {"enabled": False}}}
    p = ws / shared.SHARED
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes("﻿".encode() + json.dumps({"offered": {"github": 3}}).encode())
    assert shared.offered(ws) == {"github": 3}


def test_a_damaged_history_is_read_without_a_crash(ws, capsys):
    p = ws / cli.HISTORY
    p.parent.mkdir(parents=True, exist_ok=True)
    good = json.dumps({"who": "human:Anna", "what": "off", "name": "x"})
    p.write_bytes(b"\xff\xfe broken \x80\n" + good.encode() + b"\n")
    assert cli.main(["--dir", str(ws), "history", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)["history"]
    assert [r["name"] for r in rows] == ["x"]


def test_a_file_orch_may_not_change_is_one_sentence_not_a_traceback(ws, capsys, monkeypatch):
    def deny(*a, **k):
        raise PermissionError(13, "Permission denied", str(ws / SETTINGS))

    monkeypatch.setattr(model, "turn", deny)
    code = cli.main(["--dir", str(ws), "act", "off", "skill:orch:orch-hello", "--json"])
    assert code == 2
    err = json.loads(capsys.readouterr().out)["error"]
    assert err.startswith("orch could not read or change the file settings.local.json (Permission denied)")


def test_a_fresh_page_ask_is_rate_limited(tmp_path, monkeypatch):
    """ORCH-3871: the readers run at most every FRESH_MIN_SECONDS. A fresh ask inside that gap waits for its end and
    still gets an answer built after it asked (two quick clicks never show the state before the second)."""
    import itertools

    from orch_skills import server

    clock = [1000.0]
    monkeypatch.setattr(server.time, "monotonic", lambda: clock[0])
    calls, waits = [], []

    def gather(root):
        calls.append(clock[0])
        return {"n": len(calls)}

    def sleep(s):
        waits.append(s)
        clock[0] += s

    data = server.PageData(tmp_path, gather=gather, sleep=sleep)
    assert data.get() == {"n": 1}
    clock[0] += 0.25
    assert data.get(fresh=True) == {"n": 2}  # asked inside the gap: waited for its end, then read again
    assert waits == [server.FRESH_MIN_SECONDS - 0.25]
    for _ in range(20):  # a script that keeps asking: one read per gap, never faster
        clock[0] += 0.01
        data.get(fresh=True)
    gaps = [b - a for a, b in itertools.pairwise(calls)]
    assert len(calls) == 22 and min(gaps) >= server.FRESH_MIN_SECONDS - 1e-9
    clock[0] += 5
    n = len(calls)
    assert data.get() == {"n": n}  # a plain ask still uses the answer until FRESH_SECONDS
    clock[0] += server.FRESH_SECONDS + 1
    assert data.get() == {"n": n + 1}


def test_fresh_asks_that_wait_together_share_one_read(tmp_path):
    """Many fresh asks at once (threads) inside the gap: they wait, then one read serves them all."""
    import threading

    from orch_skills import server

    calls = []
    data = server.PageData(tmp_path, gather=lambda root: calls.append(1) or {"n": len(calls)})
    data.get()
    out = []
    ts = [threading.Thread(target=lambda: out.append(data.get(fresh=True))) for _ in range(8)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(10)
    assert len(out) == 8 and len(calls) == 2 and all(o == {"n": 2} for o in out)


def test_a_full_disk_says_so_and_not_close_a_program(monkeypatch, capsys):
    import errno

    from orch_skills import cli

    def full(args):
        raise OSError(errno.ENOSPC, "No space left on device", "/x/web.json")

    monkeypatch.setattr(cli, "run", full)
    assert cli.main(["list"]) == 2
    err = capsys.readouterr().err
    assert err.startswith("Refused: The disk is full, so orch could not save this."), err
    assert "Close any program" not in err


def test_orch_6527_help_shows_no_inner_word_of_a_hidden_command(capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["--help"])
    assert e.value.code == 0
    assert "SUPPRESS" not in capsys.readouterr().out
