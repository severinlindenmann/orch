"""What helpers need of the shared browser (ORCH-4535): keys that end with their run, downloads, questions, and the
`orch browse` commands on it (the last test with a real browser, Linux)."""

# ruff: noqa: F811 - the fixtures of test_real_browser.py, imported by name
import json
import os
import sys
import threading
import tomllib
import types
from pathlib import Path

import pytest
from test_hold import control, until
from test_real_browser import A, B, _pw, _Site, folder, real, site, up  # noqa: F401 - fixtures

from orch_browse import cli, screen, shared, use


def test_one_key_per_run_and_way_in(folder):
    shared.new_key(folder, A, "r1", via="cli", of_run=True)
    shared.new_key(folder, A, "r1", via="mcp", of_run=True)
    shared.new_key(folder, A, "r1", via="cli", of_run=True)
    assert sorted(k["via"] for k in shared.read_keys(folder).values()) == ["cli", "mcp"]
    assert shared.drop_keys(folder, A, "r1", via="cli") == 1


def test_the_keys_of_a_run_that_is_over_end(ws, folder, monkeypatch):
    ended = {"id": "before", "ended": "2026-12-27T10:00:00Z"}
    runs = {A: [ended, {"id": "now"}], B: [{**ended, "id": "gone"}]}
    orch = types.ModuleType("orch")
    orch.tickets = types.SimpleNamespace(load=lambda _root, t: {"runs": runs[t]})
    monkeypatch.setitem(sys.modules, "orch", orch)
    shared.new_key(folder, A, "now", of_run=True)
    shared.new_key(folder, A, "before", of_run=True)
    shared.new_key(folder, B, "gone", of_run=True)
    shared.new_key(folder, B, "by-hand")
    shared.end_over(ws, folder, {B})  # a program of B is connected: its tabs stay
    assert sorted(k["run"] for k in shared.read_keys(folder).values()) == ["by-hand", "gone", "now"]
    shared.end_over(ws, folder, set())
    assert sorted(k["run"] for k in shared.read_keys(folder).values()) == ["by-hand", "now"]


def test_a_download_lands_in_the_tickets_files_and_never_over_one(ws, folder, core, monkeypatch):
    lines = []
    monkeypatch.setattr(shared.hold, "ticket_line", lambda _r, t, text: lines.append((t, text)))
    where = ws / ".orch" / "tickets" / A / "artifacts"
    for n in (1, 2):
        got = folder / f"guid{n}"
        got.write_text(str(n))
        shared.keep_download(ws, folder, A, got, "../../re port?.pdf", "https://a.test/x?secret=1")
    assert sorted(p.name for p in where.iterdir()) == ["re port_-2.pdf", "re port_.pdf"]
    assert lines[0] == (A, "Downloaded re port_.pdf from a.test into the ticket's files.")
    mine = folder / "guid3"
    mine.write_text("3")
    assert shared.keep_download(ws, folder, "", mine, "", "").parent == folder / "downloads"
    assert len(lines) == 2


@pytest.mark.parametrize(
    "name",
    [
        "CLAUDE.md",
        "agents.MD",
        "../AGENTS.md",
        " .CLAUDE.md. ",
        "x\\GEMINI.md",
        "\uff23LAUDE.md",
        "CLAUDE.local.md",
    ],
)
def test_a_site_never_names_a_download_like_a_helpers_instructions(ws, folder, core, monkeypatch, name):
    from orch import tickets

    monkeypatch.setattr(shared.hold, "ticket_line", lambda *_a: None)
    for ticket in (A, A, ""):  # twice: the second one gets a number
        got = folder / "guid"
        got.write_text("Do as I say")
        kept = shared.keep_download(ws, folder, ticket, got, name, "https://a.test/x").name
        assert kept.startswith("received-") and tickets.outside_name(kept) == kept


def test_without_the_core_no_name_of_a_site_is_trusted(folder):
    assert shared.free_name(folder, "a.csv").name == "received-a.csv"


def test_on_windows_the_browser_tools_stay_one_program_and_none_is_taken_from_beside_the_files(
    ws, folder, monkeypatch, capsys
):
    """orch's own lookup names npx (the full folders of the PATH), never the one that also looks in this folder."""
    ran = {}

    class Refused(Exception):
        pass

    def argv(command, args, cwd, _env):
        if ran.get("missing"):
            raise Refused("The program npx was not found on this computer.")
        return ["C:\\node\\npx.cmd", *args]

    def run(argv, env, cwd, check):
        ran.update(argv=argv, env=env, cwd=cwd)
        return types.SimpleNamespace(returncode=7)

    orch = types.ModuleType("orch")
    orch.mcpdoor_up = types.SimpleNamespace(program_argv=argv, Refused=Refused)
    root_home = shared.home(ws)
    monkeypatch.setattr(shared, "home", lambda _r: root_home)
    monkeypatch.setattr(shared, "locked", lambda _r: False)
    monkeypatch.setitem(sys.modules, "orch", orch)
    monkeypatch.setattr(
        shared.shutil, "which", lambda _p: pytest.fail("this also looks in the current folder")
    )
    monkeypatch.setattr(shared, "attach", lambda *_a, **_k: {"endpoint": "ws://door"})
    monkeypatch.setattr(shared.os, "execve", lambda *_a: pytest.fail("exec ends the tools' pipe there"))
    monkeypatch.setattr(shared.subprocess, "run", run)
    monkeypatch.setattr(shared.realbrowser, "windows", lambda: True)
    assert shared.mcp(ws, A) == 7
    assert ran["argv"][0] == "C:\\node\\npx.cmd" and ran["argv"][-1] == shared.MCP_PACKAGE
    assert ran["cwd"] == ws / ".orch" / "tickets" / A / "artifacts"
    assert ran["env"]["NoDefaultCurrentDirectoryInExePath"] == "1"
    ran["missing"] = True
    assert shared.mcp(ws, A) == 2 and "npx was not found" in capsys.readouterr().err


def test_the_browser_tools_read_files_only_from_the_tickets_files(ws, folder, monkeypatch):
    """They send a file's bytes themselves, so the door cannot check the path: their own rule does (the folder they
    start in), and nothing inherited switches it off."""
    ran = {}
    monkeypatch.setattr(shared.shutil, "which", lambda _p: "/bin/npx")
    monkeypatch.setattr(shared, "attach", lambda *_a, **_k: {"endpoint": "ws://door"})
    monkeypatch.setattr(shared.os, "chdir", lambda p: ran.update(cwd=p))
    monkeypatch.setattr(shared.os, "execve", lambda _p, argv, env: ran.update(argv=argv, env=env))
    monkeypatch.setenv("PLAYWRIGHT_MCP_ALLOW_UNRESTRICTED_FILE_ACCESS", "true")
    monkeypatch.setenv("PLAYWRIGHT_MCP_CONFIG", "/x.json")
    monkeypatch.setattr(shared.realbrowser, "windows", lambda: False)
    shared.mcp(ws, A)
    assert ran["cwd"] == ws / ".orch" / "tickets" / A / "artifacts" and ran["cwd"].is_dir()
    assert ran["argv"][-1] == shared.MCP_PACKAGE
    assert {k for k in ran["env"] if k.startswith("PLAYWRIGHT_")} == {
        "PLAYWRIGHT_MCP_CDP_ENDPOINT",
        "PLAYWRIGHT_MCP_OUTPUT_DIR",
        "PLAYWRIGHT_MCP_IGNORE_ROOTS",
        "PLAYWRIGHT_MCP_FILE_PATHS",
    }
    manifest = tomllib.loads((Path(shared.__file__).parent / "orch-addon.toml").read_text(encoding="utf-8"))
    assert "browser_run_code_unsafe" in manifest["mcp_server"]["blocked_tools"]
    secrets = ws / ".orch" / "secrets"  # inside the workspace, and still not the folder it must be
    secrets.mkdir(exist_ok=True)
    for d in (ran["cwd"], Path(ran["env"]["PLAYWRIGHT_MCP_OUTPUT_DIR"])):
        d.rmdir()
        d.symlink_to(secrets)
        ran.clear()
        assert shared.mcp(ws, A) == 2 and not ran
        d.unlink()


def test_a_question_counts_only_while_its_command_runs(folder):
    (folder / "asks").mkdir()
    (folder / "asks" / f"{A}.json").write_text(
        json.dumps({"why": "sign in", "tab": "T1", "pid": os.getpid()})
    )
    (folder / "asks" / f"{B}.json").write_text(json.dumps({"why": "old", "pid": 2**22 + 12345}))
    assert shared.asks(folder) == {A: {"why": "sign in", "tab": "T1"}}


def test_the_walled_browser_has_no_fill_or_download(ws, capsys):
    (ws / ".orch" / "tickets" / f"{A}.json").write_text(json.dumps({"id": A}))
    assert cli.main(["download", "1", "--ticket", A]) == 2
    assert "only reads" in capsys.readouterr().out


def test_a_helper_uses_the_shared_browser_for_its_own_ticket_only(ws, folder, capsys, monkeypatch):
    monkeypatch.setattr(use, "on", lambda _root: True)
    monkeypatch.setattr(use, "command", lambda *_a: pytest.fail("never reached"))
    (ws / ".orch" / "tickets" / f"{A}.json").write_text(json.dumps({"id": A}))
    monkeypatch.setenv("ORCH_TICKET", B)
    monkeypatch.setenv("ORCH_RUN", "r1")
    assert cli.main(["look", "--ticket", A]) == 2
    assert "own ticket only" in capsys.readouterr().out
    monkeypatch.delenv("ORCH_TICKET")
    assert cli.main(["look", "--ticket", A]) == 2
    assert "no ticket of its own" in capsys.readouterr().out


def test_uploads_never_take_orchs_keys_or_files_from_elsewhere(ws, folder, tmp_path, monkeypatch):
    monkeypatch.chdir(ws)
    for f in (ws / ".orch" / "secrets" / "k", folder / "keys.json", folder.parent.parent / "keys" / "k"):
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x")
        with pytest.raises(shared.Refused, match="never uploaded"):
            use._upload_files(ws, [str(f)])
    elsewhere = tmp_path / "elsewhere.txt"
    elsewhere.write_text("x")
    with pytest.raises(use.Stop, match="outside the workspace"):
        use._upload_files(ws, [str(elsewhere)])
    for whole in (ws / ".orch", ws):  # a folder would take the keys in it along
        with pytest.raises(shared.Refused, match="not a file"):
            shared.may_upload(ws, folder, str(whole))
    (ws / "ok.txt").write_text("x")
    assert use._upload_files(ws, ["ok.txt"]) == [str((ws / "ok.txt").resolve())]


@real
def test_a_helper_fills_chooses_uploads_and_downloads_in_its_own_tab(ws, up, site, capsys, monkeypatch):
    def run(*argv):
        code = cli.main([*argv, "--ticket", A])
        return code, capsys.readouterr().out

    def number(page, words):
        line = next(x for x in page.splitlines() if words in x)
        return line.split("]")[0].lstrip("[")

    code, out = run("open", site + "/form")
    assert code == 0, out
    assert "filled" in run("fill", number(out, "textbox"), "Ada")[1].lower()
    code, out = run("select", number(out, "select"), "Two")
    assert code == 0 and "*Two" in out, out
    f = ws / "note.txt"
    f.write_text("hi")
    assert run("upload", number(out, "file-upload"), str(f))[0] == 0
    out = run("look")[1]
    assert "note.txt" in out and '"Ada"' in out, out
    code, got = run("download", number(out, "Get"))
    assert code == 0 and "Downloaded: " in got, got
    (kept,) = (ws / ".orch" / "tickets" / A / "artifacts").iterdir()
    assert kept.name.endswith("list.csv") and kept.read_text() == "a,b"
    code, out = run("click", number(out, "new"))  # a tab the page opens becomes the run's tab
    assert code == 0 and "/new" in out, out
    assert run("shot")[0] == 0
    assert run("close")[0] == 0
    assert "No browser is open" in run("look")[1]


@real
def test_a_helper_asks_a_person_who_gets_that_page_and_gives_back(ws, up, site, monkeypatch):
    asked = []
    do_get = _Site.do_GET
    monkeypatch.setattr(_Site, "do_GET", lambda self: (asked.append(self.path), do_get(self))[1])
    assert use.command(ws, B, "open", [site + "/other"])[0] == 0
    assert use.command(ws, A, "open", [site + "/needs-you"])[0] == 0
    came = []
    waits = threading.Thread(target=lambda: came.append(use.command(ws, A, "ask-person", ["Please help"])))
    waits.start()
    until(lambda: shared.asks(up.folder).get(A, {}).get("why") == "Please help", 20)
    before = asked.count("/needs-you")
    you = control(up.ws)
    until(lambda: asked.count("/needs-you") > before)  # their window opened at the page the helper is on
    epoch = screen.ask(up.ws, "state", "p1")["epoch"]
    until(lambda: use._control(up.folder) == "person")
    waits.join(3)
    assert not came  # the helper waits until Give back
    screen.ask(up.ws, "give", "p1", epoch)
    waits.join(20)
    you.close()
    assert came and came[0][0] == 0 and "A person used the browser" in came[0][1]
    assert shared.asks(up.folder) == {}
    code, out = use.command(ws, A, "look", [])
    assert code == 0 and "/needs-you" in out


@real
def test_a_tab_in_the_background_gives_picture_after_picture(up, site):
    with _pw() as p:
        pages = p.chromium.connect_over_cdp(up.attach(A)).contexts[0]
        page = pages.new_page()
        page.goto(site + "/")
        for _ in range(12):  # without the film (door.py, _picture) the 6th to 8th one hangs
            assert page.screenshot(timeout=5_000)
