"""ORCH-4320: an add-on's Home card and ticket panel (`[[home_card]]`, `[[ticket_panel]]`): listed to the page,
pulled with `orch <name> <args>`, and drawn from the place blocks only (views.PLACE_BLOCKS)."""

import json
import threading
import urllib.error
import urllib.request

from orch_dashboard.data import load_addons
from orch_dashboard.server import make_server


def _get(url):
    try:
        with urllib.request.urlopen(url, timeout=20) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b""


def _with_places(fake_orch):
    f = fake_orch.parent / "addons.json"
    rows = json.loads(f.read_text())
    rows[0]["home_card"] = [{"title": "Next runs", "args": ["card", "--json"], "size": "wide", "refresh": 60}]
    rows[0]["ticket_panel"] = [
        {"title": "Its runs", "args": ["panel", "{ticket}", "--json"], "when": ["chore"]}
    ]
    rows[1]["home_card"] = [{"title": "Off here", "args": ["card"]}]  # wiki: installed, not on
    f.write_text(json.dumps(rows))


def test_load_addons_passes_the_places_and_drops_bad_ones(ws):
    raw = [
        {
            "name": "printer",
            "active": True,
            "home_card": [
                {"title": "Printer", "args": ["card", "--json"], "optional": True},
                {"title": "<b>x</b>", "args": ["card"]},  # markup in the title
                {"title": "Bad", "args": ["../x"]},
                {"title": "Many", "args": ["a"] * 7},
                {"title": "Two", "args": ["two"], "size": "huge", "refresh": True},
                {"title": "Fourth", "args": ["four"]},  # past 3
            ],
            "ticket_panel": [
                {"title": "No slot", "args": ["panel"]},
                {"title": "Jobs", "args": ["panel", "{ticket}"], "when": ["Bad Kind!"]},
            ],
        }
    ]
    (a,) = load_addons(ws, None, raw)
    assert a["home_card"] == [
        {"title": "Printer", "args": ["card", "--json"], "size": "small", "refresh": 300, "optional": True},
    ]
    assert a["ticket_panel"] == [{"title": "Jobs", "args": ["panel", "{ticket}"], "when": "ext"}]


def test_place_endpoint_runs_the_args_and_keeps_only_place_blocks(ws, fake_orch):
    _with_places(fake_orch)
    srv = make_server(ws, 0, orch_bin=str(fake_orch))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    asked = fake_orch.parent / "asked.txt"
    try:
        st = json.loads(_get(base + "/api/state")[1])
        sched = next(a for a in st["addons"] if a["name"] == "scheduler")
        assert sched["home_card"][0]["title"] == "Next runs" and sched["ticket_panel"][0]["when"] == ["chore"]
        code, body = _get(base + "/api/addon-place?addon=scheduler&place=home&i=0")
        out = json.loads(body)
        assert code == 200 and out["state"] == "ok", body
        assert asked.read_text() == "scheduler card --json"
        assert [b["type"] for b in out["view"]["blocks"]] == [
            "stat",
            "stat",
            "stat",
            "list",
            "table",
            "chips",
        ]
        code, body = _get(base + "/api/addon-place?addon=scheduler&place=ticket&i=0&ticket=t_abc123")
        assert code == 200 and json.loads(body)["state"] == "ok"
        assert asked.read_text() == "scheduler panel t_abc123 --json"
        for gone in (
            "addon=scheduler&place=home&i=1",
            "addon=wiki&place=home&i=0",
            "addon=nope&place=home&i=0",
        ):
            code, body = _get(
                base + "/api/addon-place?" + gone
            )  # no such card (any more): plain words, no 404
            assert code == 200 and json.loads(body) == {
                "state": "error",
                "view": None,
                "as_of": None,
                "message": "This add-on is not on here now.",
            }, gone
        for bad in (
            "addon=scheduler&place=home&i=x",
            "addon=scheduler&place=ticket&i=0&ticket=../x",  # never a path or a flag in the slot
            "addon=scheduler&place=ticket&i=0&ticket=--help",
            "addon=scheduler&place=ticket&i=0",
            "addon=scheduler&place=page&i=0",
            "addon=../x&place=home&i=0",
        ):
            assert _get(base + "/api/addon-place?" + bad)[0] == 404, bad
    finally:
        srv.shutdown()
        srv.server_close()


def test_a_place_drops_row_switches_and_buttons():
    from orch_dashboard.views import place_view

    v = {
        "schema": "orch.addon-view/1",
        "generated_at": "2026-12-17T08:00:00Z",
        "header": {"status": {"label": "x", "tone": "good"}},
        "blocks": [
            {"type": "footnote", "text": "x"},
            {
                "type": "list",
                "title": "Jobs",
                "items": [{"title": "a", "toggle": {"on": True}, "actions": [{}]}],
            },
        ],
    }
    out = place_view(v)
    assert "header" not in out
    assert out["blocks"] == [{"type": "list", "title": "Jobs", "items": [{"title": "a"}]}]


def test_a_dropped_place_never_runs_a_made_up_command(ws, fake_orch):
    from orch_dashboard.views import ViewPuller

    p = ViewPuller(ws, str(fake_orch))
    out = p._pull("scheduler#home0")  # no longer kept: answered without starting anything
    assert out["state"] == "error"
    assert not (fake_orch.parent / "asked.txt").exists()


def test_the_same_card_is_one_read_whatever_way_its_number_is_written(ws, fake_orch):
    _with_places(fake_orch)
    srv = make_server(ws, 0, orch_bin=str(fake_orch))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        assert _get(base + "/api/addon-place?addon=scheduler&place=home&i=00")[0] == 200
        assert _get(base + "/api/addon-place?addon=scheduler&place=home&i=0")[0] == 200
        assert list(srv.puller.cmds) == ["scheduler#home0"]
    finally:
        srv.shutdown()
        srv.server_close()


def test_a_place_shows_five_rows_of_a_board_without_buttons_and_never_an_own_piece():
    """ORCH-4744: a card on Home stays short; an add-on's own page or piece is only on its page."""
    from orch_dashboard.views import check_view, place_view

    act = {"label": "Restart", "action": {"op": "addon.act", "args": {"verb": "restart", "target": "a"}}}
    item = {"id": "a", "title": "A", "state": {"label": "Ready"}, "actions": [act]}
    v = check_view(
        {
            "schema": "orch.addon-view/1",
            "generated_at": "2026-12-23T08:00:00Z",
            "own_page": "page.html",
            "data": {"x": 1},
            "blocks": [{"type": "own", "file": "page.html"}, {"type": "board", "items": [item] * 8}],
        }
    )
    out = place_view(v)
    (b,) = out["blocks"]
    assert "own_page" not in out and "data" not in out
    assert len(b["items"]) == 5 and b["more"] == 3 and not any("actions" in i for i in b["items"])


def test_a_place_that_refuses_shows_the_sentence_of_its_add_on(ws, tmp_path):
    """ORCH-6918: exit 2 with {"error": "<plain words>"} is the add-on's own reason; anything else stays general."""
    import sys

    from orch_dashboard.views import ViewPuller

    def said(code, out, args=("panel", "t_abc123")):
        f = tmp_path / "orch-refuses"
        f.write_text(f"#!{sys.executable}\nimport sys\nprint({out!r})\nsys.exit({code})\n")
        f.chmod(0o755)
        return ViewPuller(ws, str(f))._run("printer", 1, list(args) or None)

    general = (None, "It could not be read right now.")
    why = "The delivery service does not answer. Try again in a minute."
    assert said(2, json.dumps({"error": why})) == (None, why)
    assert said(2, json.dumps({"error": " a\n\x1b b "})) == (None, "a b")
    assert len(said(2, json.dumps({"error": "x" * 900}))[1]) == 200
    for out in ("", "no json", "[]", json.dumps({"error": 3}), json.dumps({"error": " "})):
        assert said(2, out) == general, out
    assert said(1, json.dumps({"error": why})) == general  # a crash is no refusal
    assert said(2, json.dumps({"error": why}), ()) == general  # the add-on's page keeps its own words
