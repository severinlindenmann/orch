"""Five bugs in the dashboard server found by reading (23 Dec 2026), one test each. Each test failed before its fix.

1 data.patch_ticket: a part made by a click did not count on its parent (only the done parts were read again).
2 data.patch_ticket: the clicked ticket kept the cut link (`#k=…`) of a file this workspace shared until the next
  full build; load_state and the ticket page give the whole link (ORCH-3339).
3 sessiontalk.talk: an answer is kept while the conversation file is unchanged, so the running card of a subagent
  whose helper was stopped stayed "running" for good (notices.running lets it go after 4 hours).
4 ticketfiles._xlsx: a workbook whose cells carry no reference (`r` is optional) showed its first column only.
5 mobile.load_webhooks: Turn off deleted the address, but every other open page was given the kept list with the
  deleted webhook for up to a minute.
"""

import json
import sys
import time

import pytest

from orch_dashboard import actions, data, mobile, notices, sessiontalk
from orch_dashboard import ticketfiles as tf

from .conftest import _ticket
from .test_notices import SID, _launch
from .test_ticketfiles import TID, _xlsx

PARENT = "t_other000x"


def _held(ws, *tids):
    rows = []
    for tid in tids:
        t = json.loads((ws / ".orch" / "tickets" / f"{tid}.json").read_text())
        rows.append({**t, "children": [], "parts_done": 0, "parts_total": 0})
    return {"tickets": rows, "needs": [], "runs": {}}


def _write(ws, t):
    (ws / ".orch" / "tickets" / f"{t['id']}.json").write_text(json.dumps(t))


def _parent_of(state):
    return next(x for x in state["tickets"] if x["id"] == PARENT)


def test_a_part_made_by_a_click_counts_on_its_parent_at_once(ws):
    part = _ticket("t_part00001", "First part", "open", parent=PARENT, checklist=[], questions=[], ext={})
    _write(ws, part)
    out = data.patch_ticket(ws, None, _held(ws, PARENT), part["id"])
    p = _parent_of(out)
    assert (p["children"], p["parts_done"], p["parts_total"]) == ([part["id"]], 0, 1)
    # the same part read again (a click on it) is not counted twice, and its Done counts
    again = data.patch_ticket(ws, None, out, part["id"])
    assert (_parent_of(again)["children"], _parent_of(again)["parts_total"]) == ([part["id"]], 1)
    _write(ws, {**part, "status": "active"})
    out = data.patch_ticket(ws, None, again, part["id"])
    assert (_parent_of(out)["parts_done"], _parent_of(out)["parts_total"]) == (0, 1)


def test_a_part_made_by_a_click_counts_on_its_parent_from_the_ticket_index(ws, monkeypatch):
    """The real server: every part comes from the index rows, the children and the total as the done parts do."""
    part = _ticket("t_part00002", "Second part", "open", parent=PARENT, checklist=[], questions=[], ext={})
    rows = [
        {"id": PARENT, "status": "open", "parent": None, "updated_at": "2026-12-01T10:00:00Z"},
        {"id": "t_olddone01", "status": "done", "parent": PARENT, "updated_at": "2026-11-01T10:00:00Z"},
        {"id": part["id"], "status": "open", "parent": PARENT, "updated_at": "2026-12-23T10:00:00Z"},
    ]
    monkeypatch.setattr(data, "_index_rows", lambda root: [dict(r) for r in rows])
    monkeypatch.setattr(
        data,
        "run_orch",
        lambda orch_bin, args, root, timeout=5.0: part if args[:2] == ["ticket", "show"] else None,
    )
    monkeypatch.setattr(
        data, "load_review", lambda root, orch_bin: {"cards": [], "answered": [], "accepted": []}
    )
    held = _held(ws, PARENT)
    held["tickets"][0].update(children=["t_olddone01"], parts_done=1, parts_total=1)
    p = _parent_of(data.patch_ticket(ws, data.SELF, held, part["id"]))
    assert (p["children"], p["parts_done"], p["parts_total"]) == ([part["id"], "t_olddone01"], 1, 2)


PUB = "https://publish.severin.io"
FILE_ID = "f_9q2w7e4r1t8y5u3i"
FILE_KEY = "Ex0123456789abcdefghijklmnopqrstuvwxyzABCDE"


def test_the_clicked_ticket_keeps_the_whole_link_of_a_shared_file(ws):
    from orch import net

    tid = "t_7k3f9q"
    d = net.secrets_dir(ws)
    net.write_json(d / "publish.json", {"url": PUB, "workspace": "ws_x", "token": "pt_x"}, True)
    net.write_json(d / "files" / "keys.json", {FILE_ID: FILE_KEY}, True)
    p = ws / ".orch" / "tickets" / f"{tid}.json"
    t = json.loads(p.read_text())
    t["history"].append(
        {
            "at": "2026-11-04T09:00:00Z",
            "by": "agent:x",
            "event": "note",
            "text": f"Page: {PUB}/f/{FILE_ID}#k=… ok",
        }
    )
    p.write_text(json.dumps(t))
    full = f"Page: {PUB}/f/{FILE_ID}#k={FILE_KEY} ok"
    held = data.load_state(ws, with_settings=True)
    assert full in str(next(x for x in held["tickets"] if x["id"] == tid)), (
        "the full build gives the whole link"
    )
    out = data.patch_ticket(ws, None, held, tid)
    assert full in [h.get("text") for h in next(x for x in out["tickets"] if x["id"] == tid)["history"]]
    assert FILE_KEY not in p.read_text()  # the ticket file never holds it


class _NoKeys:
    def hide_text(self, s):
        return s


def test_a_running_helper_card_leaves_the_kept_answer_when_it_is_too_old(tmp_path, monkeypatch):
    from orch import phone_results, tickets

    monkeypatch.setattr(phone_results, "value_hider", lambda root: _NoKeys())
    d = tmp_path / "claude" / "projects" / "-ws"
    d.mkdir(parents=True)
    now = time.time()
    rows = [
        {
            "type": "assistant",
            "timestamp": notices.iso(now - 120),
            "message": {"content": [{"type": "text", "text": "I started a subagent."}]},
        },
        *_launch("toolu_slow", "Check every page", notices.iso(now - 60)),
    ]
    (d / f"{SID}.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    ticket = {
        "id": "t_abcdef",
        "sessions": [{"agent": "claude", "id": SID, "last_used": "2026-12-09T10:00:00Z"}],
    }
    monkeypatch.setattr(tickets, "load", lambda root, tid: ticket)
    sessiontalk._CACHE.clear()

    def running():
        return [
            c["name"] for c in sessiontalk.talk(tmp_path, "t_abcdef")["turns"] if c.get("state") == "running"
        ]

    assert running() == ["Check every page"]
    assert running() == ["Check every page"], "kept while the file is unchanged"
    # the helper was stopped: its conversation file never changes again, and five hours pass
    monkeypatch.setattr(time, "time", lambda: now + 5 * 3600)
    assert running() == []


def test_a_workbook_without_cell_references_shows_every_column(tmp_path):
    """`r` on a cell is optional (ECMA-376): without it a cell is the next one of its row. A cell that names its
    place after such cells still lands there."""
    root = tmp_path / "ws"
    d = root / ".orch" / "tickets" / TID / "artifacts"
    d.mkdir(parents=True)
    sheet = (
        b"<row><c t='inlineStr'><is><t>Name</t></is></c><c t='inlineStr'><is><t>Price</t></is></c>"
        b"<c t='inlineStr'><is><t>Stock</t></is></c></row>"
        b"<row><c t='inlineStr'><is><t>Tea</t></is></c><c><v>4.5</v></c><c><v>12</v></c></row>"
        b"<row><c><v>1</v></c><c r='C3'><v>3</v></c><c><v>4</v></c></row>"
    )
    (d / "export.xlsx").write_bytes(_xlsx(sheet))
    code, got = tf.info(root, TID, "artifacts", "export.xlsx")
    assert code == 200
    assert got["columns"] == ["Name", "Price", "Stock"]
    assert got["rows"] == [["Tea", "4.5", "12"], ["1", "", "3", "4"]]
    assert got["colCount"] == 4


WEBHOOKS = {
    "schema": "orch.webhooks/1",
    "incoming": [{"id": "wh_abcdefghij", "name": "Shop"}],
    "outgoing": [],
}


@pytest.fixture
def relay_orch(tmp_path):
    f, log = tmp_path / "orch", tmp_path / "calls.jsonl"
    f.write_text(f"""#!{sys.executable}
import json, sys
a = sys.argv[1:]
open({str(log)!r}, "a").write(json.dumps(a) + "\\n")
if a[:2] == ["addon", "list"]: print(json.dumps([{{"name": "relay", "active": True}}]))
elif a[:3] == ["relay", "webhook", "view"]: print(json.dumps({WEBHOOKS!r}))
elif a[:3] == ["relay", "webhook", "delete"]: print("{{}}")
else: sys.exit(2)
""")
    f.chmod(0o755)
    return str(f), log


def test_turn_off_forgets_the_kept_webhook_list(ws, relay_orch):
    orch, log = relay_orch
    mobile._WEBHOOKS.clear()
    data.forget_static()

    def views():
        return [
            c for c in map(json.loads, log.read_text().splitlines()) if c[:3] == ["relay", "webhook", "view"]
        ]

    try:
        assert mobile.load_webhooks(ws, orch) == WEBHOOKS
        assert mobile.load_webhooks(ws, orch) == WEBHOOKS and len(views()) == 1, "kept for a minute"
        code, _text, _extra = actions.run_op(ws, orch, "webhook.off", {"id": "wh_abcdefghij"}, session=True)
        assert code == 200
        mobile.load_webhooks(ws, orch)  # another open page asks, without `fresh`
        assert len(views()) == 2, "the list is read again after Turn off"
    finally:
        mobile._WEBHOOKS.clear()
        data.forget_static()
