"""ORCH-4224 (Spaces 3): the Spaces list and one Space's page. What the page reads (one space with its rows and
files, the list with counts), what its clicks send to orch (space.* ops) and how a to-do's file is served."""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from orch import spaces

from orch_dashboard import actions, data

BY = "human:Severin"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24


@pytest.fixture
def space(tmp_path):
    root = tmp_path / "Pilatus"
    (root / ".orch").mkdir(parents=True)
    sp = spaces.create(root, "Fernscout Mini", BY, goal="Live before the ski season ends", icon="🔭")
    return root, sp["id"]


# --- what the page sends --------------------------------------------------------------------------------------


def test_new_space_sends_name_goal_and_end():
    argv = actions.build_argv(
        "space.new", {"name": "Fernscout Mini", "goal": "Live by March", "ends": "2027-03-31"}
    )
    assert argv[:2] == ["space", "new"]
    assert "--goal=Live by March" in argv and "--ends=2027-03-31" in argv
    assert argv[-1] == "Fernscout Mini"


def test_add_line_sends_stage_then_space_and_text_last():
    argv = actions.build_argv(
        "space.todo", {"space": "s_abc123", "text": "Ask the shop for its logo", "stage": "now"}
    )
    assert argv[:2] == ["space", "todo"]
    assert argv[-2:] == ["s_abc123", "Ask the shop for its logo"]
    assert argv.index("--stage=now") < argv.index("s_abc123")


def test_a_to_do_note_and_a_file_taken_off():
    argv = actions.build_argv(
        "space.todo", {"space": "s_abc123", "item": "d1", "note": "", "remove": ["wall.png"]}
    )
    assert "--item=d1" in argv and "--note=" in argv and "--remove-file=wall.png" in argv


def test_a_ticket_row_is_never_changed_as_a_to_do():
    with pytest.raises(actions.BadRequest):
        actions.build_argv("space.todo", {"space": "s_abc123", "item": "t_abcdef", "note": "x"})


def test_drag_sends_the_stage_and_the_row_it_lands_before():
    argv = actions.build_argv(
        "space.move", {"space": "s_abc123", "item": "d2", "stage": "later", "before": "t_abcdef"}
    )
    assert "--stage=later" in argv and "--before=t_abcdef" in argv


@pytest.mark.parametrize(
    "op,args",
    [
        ("space.move", {"space": "s_abc123", "item": "d1", "stage": "soon"}),
        ("space.todo", {"space": "../x", "text": "x"}),
        ("space.done", {"space": "s_abc123", "item": "d1; rm"}),
        ("space.new", {"name": "x", "extra": 1}),
    ],
)
def test_bad_values_are_refused(op, args):
    with pytest.raises(actions.BadRequest):
        actions.build_argv(op, args)


def test_tick_done_and_its_undo():
    argv = actions.build_argv("space.done", {"space": "s_abc123", "item": "d1"})
    assert argv[:4] == ["space", "done", "s_abc123", "d1"] and "--undo" not in argv
    assert "--undo" in actions.build_argv("space.done", {"space": "s_abc123", "item": "d1", "undo": True})


def test_space_clicks_need_the_page_session(tmp_path):
    with pytest.raises(actions.NeedsPerson):
        actions.run_op(tmp_path, actions.SELF, "space.todo", {"space": "s_abc123", "text": "x"})


def test_pasted_files_go_to_orch_as_files_and_the_copy_is_removed(tmp_path, act_orch):
    files = [{"name": "wall.png", "data": base64.b64encode(PNG).decode()}]
    status, _text, _ = actions.run_op(
        tmp_path,
        str(act_orch),
        "space.todo",
        {"space": "s_abc123", "text": "Solar panel", "stage": "now", "files": files},
        session=True,
    )
    assert status == 200
    call = json.loads((act_orch.parent / "calls.jsonl").read_text().splitlines()[-1])
    assert call[:2] == ["space", "todo"] and call[-2:] == ["s_abc123", "Solar panel"]
    picked = [a.split("=", 1)[1] for a in call if a.startswith("--file=")]
    assert len(picked) == 1 and picked[0].endswith("wall.png")
    assert not Path(picked[0]).exists()


# --- what the page reads ------------------------------------------------------------------------------------


def test_the_space_page_has_its_rows_and_every_file(space):
    root, sid = space
    pic = root / "wall.png"
    pic.write_bytes(PNG)
    spaces.todo(
        root,
        sid,
        BY,
        text="Solar panel or power outlet",
        stage="now",
        files=[str(pic)],
        note="No outlet outside.",
    )
    view = data.load_space(root, sid)
    todo = next(r for r in view["rows"] if r.get("id") == "d1")
    assert todo["note"] == "No outlet outside." and todo["stage"] == "now"
    assert [f["name"] for f in view["files"] if f.get("todo") == "d1"] == ["wall.png"]


def test_a_missing_space_is_none(space):
    root, _sid = space
    assert data.load_space(root, "s_nothere") is None


def test_the_list_counts_top_rows_and_keeps_finished(space):
    root, sid = space
    spaces.todo(root, sid, BY, text="Ask for the logo")
    other = spaces.create(root, "New flat in Bern", BY)
    spaces.finish(root, other["id"], BY)
    page = data.load_spaces_page(root)
    by = {s["id"]: s for s in page["spaces"]}
    assert by[sid]["name"] == "Fernscout Mini" and by[sid]["icon"] == "🔭"
    assert by[other["id"]]["finished_at"]


# --- a to-do's file -------------------------------------------------------------------------------------------


def _get(base, path):
    try:
        with urllib.request.urlopen(base + path) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


@pytest.fixture
def file_server(tmp_path, act_orch):
    import threading

    from orch_dashboard.server import make_server

    root = tmp_path / "Pilatus"
    (root / ".orch" / "tickets").mkdir(parents=True)
    sid = spaces.create(root, "Fernscout Mini", BY)["id"]
    (root / "wall.png").write_bytes(PNG)
    (root / "plan.txt").write_text("<script>alert(1)</script>")
    spaces.todo(root, sid, BY, text="Solar panel", files=[str(root / "wall.png"), str(root / "plan.txt")])
    srv = make_server(root, 0, orch_bin=str(act_orch))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", sid
    srv.shutdown()
    srv.server_close()


def test_a_picture_shows_inline_other_files_download(file_server):
    base, sid = file_server
    status, hdr, body = _get(base, f"/api/space/{sid}/file/wall.png")
    assert status == 200 and body == PNG and hdr["Content-Type"] == "image/png"
    assert hdr["Content-Disposition"].startswith("inline") and "sandbox" in hdr["Content-Security-Policy"]
    status, hdr, _ = _get(base, f"/api/space/{sid}/file/plan.txt")
    assert status == 200 and hdr["Content-Type"] == "application/octet-stream"
    assert hdr["Content-Disposition"].startswith("attachment") and hdr["X-Content-Type-Options"] == "nosniff"
    status, hdr, _ = _get(base, f"/api/space/{sid}/file/wall.png?dl=1")
    assert hdr["Content-Disposition"].startswith("attachment")


def test_a_name_outside_the_space_is_not_found(file_server):
    base, sid = file_server
    for name in ("..%2F..%2F.orch%2Fconfig.toml", "nothere.png"):
        assert _get(base, f"/api/space/{sid}/file/{name}")[0] == 404


def test_text_that_starts_with_a_dash_is_never_a_flag():
    argv = actions.build_argv("space.new", {"name": "--ends=2020-01-01"})
    assert argv[-2:] == ["--", "--ends=2020-01-01"]
    argv = actions.build_argv("space.todo", {"space": "s_abc123", "text": "- buy bus tickets"})
    assert argv[-3:] == ["s_abc123", "--", "- buy bus tickets"]


def test_run_now_sends_the_items_after_links_and_model():
    argv = actions.build_argv(
        "space.run",
        {
            "space": "s_abc123",
            "items": [{"item": "d1"}, {"item": "d2", "after": "d1"}, {"item": "t_abcdef"}],
            "model": "sonnet",
        },
    )
    assert argv[:3] == ["space", "run", "s_abc123"]
    # the flags first, then --by <person> and --json (who is the person's own), then the items after "--"
    assert argv[:5] == ["space", "run", "s_abc123", "--after=d2=d1", "--model=sonnet"]
    assert argv[argv.index("--by") + 2 :] == ["--json", "--", "d1", "d2", "t_abcdef"]


@pytest.mark.parametrize(
    "args",
    [
        {"space": "s_abc123", "items": []},
        {"space": "s_abc123", "items": [{"item": f"d{i}"} for i in range(1, 22)]},
        {"space": "s_abc123", "items": [{"item": "d1"}, {"item": "d1"}]},
        {"space": "s_abc123", "items": [{"item": "d1", "after": "d1"}]},
        {"space": "s_abc123", "items": [{"item": "d1", "after": "d2"}]},
        {"space": "s_abc123", "items": [{"item": "d1; rm"}]},
        {"space": "s_abc123", "items": [{"item": "d1", "x": 1}]},
        {"space": "s_abc123", "items": [{"item": "d1"}], "model": "gpt"},
        {"space": "../x", "items": [{"item": "d1"}]},
    ],
)
def test_run_now_bad_values_are_refused(args):
    with pytest.raises(actions.BadRequest):
        actions.build_argv("space.run", args)


def test_take_out_of_run_now():
    argv = actions.build_argv("space.unrun", {"space": "s_abc123", "item": "t_abcdef"})
    assert argv[:4] == ["space", "unrun", "s_abc123", "t_abcdef"]
    with pytest.raises(actions.BadRequest):
        actions.build_argv("space.unrun", {"space": "s_abc123", "item": "x y"})


def test_run_now_has_the_start_timeout():
    assert actions._op_timeout("space.run", {}) == 180
