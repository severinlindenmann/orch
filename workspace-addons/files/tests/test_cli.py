import json
import os
import sys
import time
import tomllib
from pathlib import Path

from conftest import write

from orch_files import cli, index, service
from orch_files.cli import main

SRC = Path(__file__).resolve().parents[1] / "src" / "orch_files"


def run(capsys, *argv):
    code = main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err


def test_search_json(ws, capsys):
    code, out, _ = run(capsys, "--dir", str(ws), "search", "muller", "--json")
    assert code == 0
    res = json.loads(out)
    assert (
        res["items"][0]["path"] == "Finance/summary.md"
        and res["items"][0]["line"] == "Müller invoiced in March"
    )
    assert (ws / ".orch" / "cache" / "files" / "index.db").exists()


def test_search_words_and_plain_output(ws, capsys):
    code, out, _ = run(capsys, "--dir", str(ws), "search", "price", "check")
    assert code == 0 and "Finance/summary.md" in out and "found among" in out
    assert out.splitlines()[-1].startswith("Next: open a matching file")
    code, out, _ = run(capsys, "--dir", str(ws), "search", "birthday", "cake", "--no-refresh")
    assert code == 0 and "Nothing found" in out
    assert out.splitlines()[-1].startswith("Next: try another word")


def test_stopped_status_offers_a_way_to_open_files(ws, capsys):
    code, out, _ = run(capsys, "--dir", str(ws), "status")
    assert code == 1 and out.splitlines()[-1] == "Next: open Files with orch files open"
    code, out, _ = run(capsys, "--dir", str(ws), "status", "--json")
    assert code == 1 and json.loads(out) == {"running": False}


def test_index_command(ws, capsys):
    code, out, _ = run(capsys, "--dir", str(ws), "index", "--json")
    data = json.loads(out)
    assert (
        code == 0
        and data["ready"]
        and data["total"] >= 10
        and data["unread"] == 0
        and data["index_bytes"] > 0
    )


def test_no_workspace(tmp_path, capsys):
    code, _, err = run(capsys, "--dir", str(tmp_path), "search", "x")
    assert code == 2 and "No orch workspace" in err


def test_missing_search_support_names_an_alternative(ws, capsys, monkeypatch):
    monkeypatch.setattr(index, "has_fts5", lambda: False)
    code, out, _ = run(capsys, "--dir", str(ws), "search", "map", "--json")
    assert code == 2 and "search in your file manager" in json.loads(out)["error"]


def test_manifest_and_skill():
    m = tomllib.loads((SRC / "orch-addon.toml").read_text())
    assert m["name"] == "files" and m["run"] == "orch_files" and m["background"] is True
    assert m["dashboard"]["stage"] == "preview" and m["dashboard"]["icon"] == "folder"
    assert m["page"]["path"] == "/"
    assert not m.get("recommended")  # opt-in: never turned on by orch init --recommended
    assert (SRC / m["skill"] / "SKILL.md").exists() and (SRC / m["agents_block"]).exists()
    assert ".orch/cache/files/" in m["gitignore"]
    block = (SRC / m["agents_block"]).read_text()
    assert block.startswith("## orch-files") and "orch files search" in block


def test_core_accepts_the_manifest():
    from orch import addons

    m = addons.parse_manifest(SRC / "orch-addon.toml")
    assert m["dashboard"]["stage"] == "preview" and m["name"] == "files"


def _dashboard(monkeypatch, tty=True):
    from orch import pagelaunch, term

    from orch_files import service

    seen = []
    monkeypatch.setattr(pagelaunch, "dashboard_url", lambda root, page: ("http://127.0.0.1:8777", None))
    monkeypatch.setattr(pagelaunch, "launch_url", lambda root, server, url: f"{url}#launch=tok-{server}")
    monkeypatch.setattr(pagelaunch, "open_browser", seen.append)
    monkeypatch.setattr(term, "is_terminal", lambda s: tty)
    monkeypatch.setattr(service, "start", lambda root: {"pid": 42, "port": 8433})
    return seen


def test_open_shows_files_in_the_dashboard_signed_in(ws, capsys, monkeypatch):
    """ORCH-4975: the page's own address has no sign-in, so its data would stay closed there."""
    seen = _dashboard(monkeypatch)
    code, out, _ = run(capsys, "--dir", str(ws), "open")
    assert code == 0 and seen == ["http://127.0.0.1:8777/#addon/files#launch=tok-dashboard"]
    assert "http://127.0.0.1:8777/#addon/files" in out and "launch=" not in out
    code, out, _ = run(capsys, "--dir", str(ws), "open", "--no-open", "--json")
    assert json.loads(out)["url"] == "http://127.0.0.1:8777/#addon/files" and len(seen) == 1
    code, out, _ = run(capsys, "--dir", str(ws), "start", "--json")
    assert json.loads(out)["url"] == "http://127.0.0.1:8433"  # what the dashboard connects to


def test_open_without_a_terminal_carries_no_sign_in(ws, capsys, monkeypatch):
    seen = _dashboard(monkeypatch, tty=False)
    assert run(capsys, "--dir", str(ws), "open")[0] == 0
    assert seen == ["http://127.0.0.1:8777/#addon/files"]


def test_open_without_the_dashboard_says_what_to_do_and_starts_nothing(ws, capsys, monkeypatch):
    from orch import addons

    from orch_files import service

    monkeypatch.setattr(addons, "active_manifests", lambda root: {"files": {}})
    monkeypatch.setattr(service, "start", lambda root: 1 / 0)
    code, _, err = run(capsys, "--dir", str(ws), "open")
    assert code == 2 and "Turn it on: orch addon add dashboard" in err


def test_a_slow_check_never_holds_a_search_up(built, capsys, monkeypatch):
    """ORCH-4755: the check for changed files took 21 to 46 s on a big workspace; the search answers from the index
    after SEARCH_WAIT and says that the check goes on."""
    asked = []
    monkeypatch.setattr(service, "refresh_in_background", lambda root: asked.append(root) or True)
    monkeypatch.setattr(cli, "SEARCH_WAIT", 0.2)
    t0 = time.monotonic()
    code, out, _ = run(capsys, "--dir", str(built), "search", "muller", "--json")
    res = json.loads(out)
    assert code == 0 and len(asked) == 1 and time.monotonic() - t0 < 5
    assert res["checking"] is True and res["items"][0]["path"] == "Finance/summary.md"
    code, out, _ = run(capsys, "--dir", str(built), "search", "muller")
    assert "orch still looks for new and changed files" in out


def test_a_search_finds_a_file_made_just_before_it(built, capsys, monkeypatch):
    """The background check is a real process here: it ends within the wait and the new file is found."""
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(p for p in sys.path if p))
    monkeypatch.setattr(cli, "SEARCH_WAIT", 60)
    write(built, "Sales/blueberry-plan.md", "# Plan\nBlueberry muffins in May\n")
    code, out, _ = run(capsys, "--dir", str(built), "search", "muffins", "--json")
    res = json.loads(out)
    assert code == 0 and res["checking"] is False
    assert [i["path"] for i in res["items"]] == ["Sales/blueberry-plan.md"]


def test_a_check_that_cannot_start_in_the_background_runs_here(built, capsys, monkeypatch):
    monkeypatch.setattr(service, "refresh_in_background", lambda root: False)
    write(built, "Sales/blueberry-plan.md", "Blueberry muffins in May\n")
    code, out, _ = run(capsys, "--dir", str(built), "search", "muffins", "--json")
    res = json.loads(out)
    assert code == 0 and res["checking"] is False and len(res["items"]) == 1


def test_a_search_never_waits_long_for_another_check_when_none_can_start(built, capsys, monkeypatch):
    from orch.procs import file_lock

    monkeypatch.setattr(service, "refresh_in_background", lambda root: False)
    monkeypatch.setattr(cli, "SEARCH_WAIT", 0.1)
    with file_lock(index.cache_dir(built) / "refresh.lock") as got:
        assert got
        code, out, _ = run(capsys, "--dir", str(built), "search", "muller", "--json")
    res = json.loads(out)
    assert code == 0 and res["checking"] is True and res["items"][0]["path"] == "Finance/summary.md"


def test_stop_works_on_a_full_disk(tmp_path, monkeypatch):
    """ORCH-5551: its lock file could not be written, so `orch stop` left this page running."""
    import errno

    from orch_files import service

    def full(root):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(service, "_one_at_a_time", full)
    monkeypatch.setattr(service, "_stop", lambda root: "stopped")
    assert service.stop(tmp_path) == "stopped"


def test_status_of_a_busy_server_says_busy_not_stopped(ws, capsys, monkeypatch):
    """Our own process is alive but does not answer (ORCH-5413): status must agree with start."""
    rec = {"pid": os.getpid(), "port": 8999, "nonce": "ab" * 16, "started": "x"}
    monkeypatch.setattr(service, "_record", lambda root: rec)
    monkeypatch.setattr(service, "_check", lambda *a: service.SLOW)
    monkeypatch.setattr(service, "ANSWER_WAIT", 0.0)
    assert cli.main(["--dir", str(ws), "status"]) == 0
    out = capsys.readouterr().out
    assert "Files is busy and does not answer" in out and "not running" not in out
    assert cli.main(["--dir", str(ws), "status", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["running"] is True and data["busy"] is True and data["url"] == service.url(8999)
    assert service.running(ws) is None  # still never handed out as proven
