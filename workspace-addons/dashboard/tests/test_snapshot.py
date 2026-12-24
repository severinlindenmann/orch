import json
import re

from orch_dashboard import cli
from orch_dashboard.snapshot import _shown, publish_snapshot, render_snapshot, write_snapshot


def test_snapshot_single_file(ws):
    html = render_snapshot(ws)
    assert "window.ORCH_SNAPSHOT=" in html and "<style>" in html
    assert 'href="style.css"' not in html and 'src="app.js"' not in html and 'href="tokens.css"' not in html
    data = json.loads(re.search(r"window\.ORCH_SNAPSHOT=(.*?);</script>", html, re.DOTALL).group(1))
    assert any(t["id"] == "t_7k3f9q" for t in data["tickets"])
    assert "orn_SECRET" not in html and "weekly report query" not in html  # inbox text stays local


def test_snapshot_escapes_script_close(ws):
    p = ws / ".orch" / "tickets" / "t_other000x.json"
    t = json.loads(p.read_text())
    t["title"] = "</script><script>alert(1)</script>"
    p.write_text(json.dumps(t))
    html = render_snapshot(ws)
    assert "</script><script>alert(1)" not in html


def test_write_and_cli(ws, tmp_path, capsys):
    out = tmp_path / "s.html"
    assert write_snapshot(ws, out) == out and out.stat().st_size > 1000
    assert cli.main(["--dir", str(ws), "snapshot", "--out", str(tmp_path / "c.html")]) == 0
    assert (tmp_path / "c.html").is_file()


def test_cli_without_workspace(tmp_path):
    assert cli.main(["--dir", str(tmp_path)]) == 2


def test_publish_calls_orch_publish_app(ws):
    calls = []

    class R:
        returncode = 0

    publish_snapshot(ws, run=lambda cmd: calls.append(cmd) or R())
    assert calls[0][:3] == ["orch", "publish", "app"]


def test_publish_folder_is_a_deployable_static_app(ws):
    import tomllib

    seen = {}

    class R:
        returncode = 0

    def fake(cmd):
        from pathlib import Path

        folder = Path(cmd[3])
        seen["cmd"] = cmd
        seen["toml"] = tomllib.loads((folder / "app.toml").read_text())
        seen["index"] = (folder / "index.html").is_file()
        return R()

    assert publish_snapshot(ws, run=fake) == 0
    assert seen["cmd"][-1] == "--private" and seen["index"]
    m = seen["toml"]
    assert m["stack"] == "static" and m["public"] is False and re.fullmatch(r"[a-z0-9-]{2,40}", m["name"])
    assert "start" not in m and "health" not in m


def test_snapshot_logo_is_inline(ws):
    html = render_snapshot(ws)
    assert 'href="favicon.svg"' not in html and "apple-touch-icon" not in html
    assert "manifest.webmanifest" not in html
    assert 'src="logo.svg"' not in html and "data:image/svg+xml;base64," in html


def _has_ext_and_addons(ws, fake_orch, with_addons):
    html = render_snapshot(ws, with_addons=with_addons, orch_bin=str(fake_orch))
    return json.loads(re.search(r"window\.ORCH_SNAPSHOT=(.*?);</script>", html, re.DOTALL).group(1)), html


def test_snapshot_leaves_add_ons_out_by_default(ws, fake_orch):
    data, html = _has_ext_and_addons(ws, fake_orch, False)
    assert data["addons"] == [] and "views" not in data
    assert all("ext" not in t for t in data["tickets"]) and "Schedule" not in html.split("<script>")[1]


def test_snapshot_with_addons_includes_tab_rows_and_one_view(ws, fake_orch):
    data, _ = _has_ext_and_addons(ws, fake_orch, True)
    assert [a["name"] for a in data["addons"]] == ["scheduler"]
    assert data["views"]["scheduler"]["state"] == "ok"
    assert any("ext" in t for t in data["tickets"])
    assert cli.main(["--dir", str(ws), "snapshot", "--with-addons", "--out", str(ws / "s.html")]) == 0


def _lessons_in_pages(fake_orch, total, per=50):
    """The fake add-on keeps `total` lessons in pages of `per`: view.json is page 1, view-<k>.json page k."""
    d, base = fake_orch.parent, json.loads((fake_orch.parent / "view.json").read_text())
    of = -(-total // per)
    for k in range(1, of + 1):
        rows = [{"title": f"Lesson {total - i}"} for i in range((k - 1) * per, min(k * per, total))]
        page = {"at": k, "of": of, "from": (k - 1) * per}
        lst = {"type": "list", "title": "Saved lessons", "count": total, "page": page, "items": rows}
        view = {**base, "blocks": [lst]}
        (d / ("view.json" if k == 1 else f"view-{k}.json")).write_text(json.dumps(view))


def _titles(pulled):
    return [it["title"] for it in pulled["view"]["blocks"][0]["items"]]


def test_snapshot_with_addons_holds_the_later_pages_of_a_long_list(ws, fake_orch):
    """ORCH-5505: only page 1 went into the copy, so Next showed page 1 again and lesson 51 could not be reached."""
    _lessons_in_pages(fake_orch, 120)
    data, _ = _has_ext_and_addons(ws, fake_orch, True)
    assert _titles(data["views"]["scheduler"])[0] == "Lesson 120"
    later = data["view_pages"]["scheduler"]
    assert sorted(later) == ["2", "3"]
    assert _titles(later["2"])[0] == "Lesson 70" and later["2"]["view"]["blocks"][0]["page"]["at"] == 2
    assert _titles(later["3"]) == [f"Lesson {n}" for n in range(20, 0, -1)]


def test_snapshot_holds_a_capped_number_of_pages_and_stops_at_a_page_that_fails(ws, fake_orch, monkeypatch):
    from orch_dashboard import snapshot

    _lessons_in_pages(fake_orch, 120, per=10)  # 12 pages
    monkeypatch.setattr(snapshot, "MAX_COPY_PAGES", 5)
    data, _ = _has_ext_and_addons(ws, fake_orch, True)
    assert sorted(data["view_pages"]["scheduler"], key=int) == ["2", "3", "4", "5"]
    (fake_orch.parent / "view-4.json").write_text("not json")  # no hole in the copy: the pages before it stay
    data, _ = _has_ext_and_addons(ws, fake_orch, True)
    assert sorted(data["view_pages"]["scheduler"]) == ["2", "3"]


def test_snapshot_of_a_short_list_holds_no_later_pages(ws, fake_orch):
    data, _ = _has_ext_and_addons(ws, fake_orch, True)
    assert "view_pages" not in data
    assert not (fake_orch.parent / "asked.txt").exists(), "no page was asked for"


def test_snapshot_preserves_project_and_local_reference_text(ws):
    ticket = ws / ".orch/tickets/t_weekly01.json"
    t = json.loads(ticket.read_text())
    t["refs"] = [{"kind": "file", "path": "docs/notes.md"}]
    ticket.write_text(json.dumps(t))
    local = ws / ".orch/local/refs"
    local.mkdir(parents=True)
    (local / "t_weekly01.json").write_text(
        json.dumps([{"kind": "file", "path": "/outside/private.txt", "local": True}])
    )
    html = render_snapshot(ws)
    data = json.loads(re.search(r"window\.ORCH_SNAPSHOT=(.*?);</script>", html, re.DOTALL).group(1))
    refs = next(t for t in data["tickets"] if t["id"] == "t_weekly01")["refs"]
    assert [r["path"] for r in refs] == ["docs/notes.md"]  # a shared snapshot carries no local path
    assert "/outside/private.txt" not in html
    from orch_dashboard.data import read_ticket

    # the live page's links come with the whole ticket (ORCH-522: live rows carry none)
    live = read_ticket(ws, None, "t_weekly01")["refs"]
    assert [r["path"] for r in live] == ["docs/notes.md", "/outside/private.txt"]


def test_a_copy_carries_no_data_of_an_own_page():
    """ORCH-4744: an own page never opens in a copy, so its data stays here; the ready blocks go along."""
    view = {"data": {"pin": "HIDDEN"}, "own_page": "page.html", "notice": "n",
            "blocks": [{"type": "own", "file": "piece.html"}, {"type": "headline", "title": "Fine"}]}  # fmt: skip
    got = _shown({"state": "ok", "view": view})
    assert got["view"] == {"notice": "n", "blocks": [{"type": "headline", "title": "Fine"}]}
    assert _shown({"state": "error", "view": None}) == {"state": "error", "view": None}
