"""ORCH-3722 (owner, 10 Dec: prune after 30 days): handled messages older than 30 days leave
inbox-seen.json and .orch/inbox together; newer ones, unhandled ones and entries without a readable time
stay. ORCH-5497: so does a message a ticket that is not closed, or an Inbox item on no ticket, still needs."""

import json
from datetime import UTC, datetime, timedelta

import test_inbox_place as placed
import test_relay_answer_back as asked
import test_relay_hand_over_result as handed
from test_relay_client import connect

from orch import inbox_place, relay, tickets


def _at(days: float) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _mid(n: int) -> str:
    return f"m_{n:016d}"


def _setup(root, seen: dict, files: list[str]):
    d = root / ".orch" / "inbox"
    d.mkdir(parents=True, exist_ok=True)
    for mid in files:
        (d / f"{mid}.json").write_text(json.dumps({"id": mid, "type": "text"}))
    (root / ".orch" / "inbox-seen.json").write_text(json.dumps(seen))


def _seen(root) -> dict:
    return json.loads((root / ".orch" / "inbox-seen.json").read_text())


def test_old_handled_messages_leave_both_places(tmp_path):
    old, new, waiting, odd = _mid(1), _mid(2), _mid(3), _mid(4)
    _setup(
        tmp_path,
        {old: _at(31), new: _at(29), odd: "some day", f"ws_peer/{_mid(5)}": _at(40)},
        [old, new, waiting, odd, _mid(5)],
    )
    assert relay.prune_inbox(tmp_path) == 2
    assert set(_seen(tmp_path)) == {new, odd}
    left = {f.stem for f in (tmp_path / ".orch" / "inbox").glob("m_*.json")}
    assert left == {new, waiting, odd}  # an unhandled message is never pruned, however old
    assert relay.prune_inbox(tmp_path) == 0


def test_thirty_days_is_the_edge():
    assert relay.INBOX_KEEP >= 30 * 24 * 3600  # never shorter than the age msgtrust still takes in


def test_a_file_that_cannot_be_removed_stays_seen(tmp_path, monkeypatch):
    """Removing the seen entry first would make a held file look new again on the next pass."""
    old = _mid(1)
    _setup(tmp_path, {old: _at(45)}, [old])
    real = type(tmp_path).unlink

    def held(self, *a, **k):
        if self.name == f"{old}.json":
            raise PermissionError(13, "in use")
        return real(self, *a, **k)

    monkeypatch.setattr(type(tmp_path), "unlink", held)
    assert relay.prune_inbox(tmp_path) == 0
    assert old in _seen(tmp_path) and (tmp_path / ".orch" / "inbox" / f"{old}.json").exists()


def test_an_id_a_newer_entry_still_names_keeps_its_file(tmp_path):
    mid = _mid(7)
    _setup(tmp_path, {mid: _at(50), f"ws_peer/{mid}": _at(2)}, [mid])
    assert relay.prune_inbox(tmp_path) == 1
    assert _seen(tmp_path) == {f"ws_peer/{mid}": _seen(tmp_path)[f"ws_peer/{mid}"]}
    assert (tmp_path / ".orch" / "inbox" / f"{mid}.json").exists()


def test_nothing_old_writes_nothing(tmp_path):
    _setup(tmp_path, {_mid(1): _at(1)}, [_mid(1)])
    p = tmp_path / ".orch" / "inbox-seen.json"
    before = p.stat().st_mtime_ns
    assert relay.prune_inbox(tmp_path) == 0
    assert p.stat().st_mtime_ns == before


def test_orch_relay_inbox_prunes(proj, run, rel):
    connect(run, rel)
    old, new = _mid(11), _mid(12)
    _setup(proj, {old: _at(33), new: _at(3)}, [old, new])
    assert run("relay", "inbox")[0] == 0
    assert old not in _seen(proj) and new in _seen(proj)
    assert not (proj / ".orch" / "inbox" / f"{old}.json").exists()


# ------------------------------------------------------------------ ORCH-5497: what is still needed stays


def _age(root, mid: str, days: float) -> None:
    """The message was handled `days` ago."""
    s = _seen(root)
    assert mid in s
    s[mid] = _at(days)
    (root / ".orch" / "inbox-seen.json").write_text(json.dumps(s))


def _file(root, mid: str):
    return root / ".orch" / "inbox" / f"{mid}.json"


def test_a_task_handed_over_31_days_ago_still_sends_its_result_back(proj, run, rel):
    handed.connect(run, rel)
    tid = handed._taken(proj, run, rel)
    _age(proj, handed.HAND_OVER, 31)
    assert run("relay", "inbox")[0] == 0  # the pass that prunes
    assert _file(proj, handed.HAND_OVER).exists() and handed.HAND_OVER in _seen(proj)
    handed._finish(proj, run, tid)
    assert run("relay", "inbox")[0] == 0
    assert [m["type"] for m in handed._back(rel)] == ["file", "text"]
    assert "Result sent to Reports" in [h["text"] for h in tickets.load(proj, tid)["history"]]


def test_a_ticket_made_from_a_text_31_days_ago_still_sends_its_answer(proj, run, rel):
    asked._listed(rel)
    connect(run, rel)
    tid = asked._request(proj, run, rel)
    _age(proj, asked.ASK, 31)
    assert run("relay", "inbox")[0] == 0
    assert _file(proj, asked.ASK).exists() and asked.ASK in _seen(proj)
    asked._finish(proj, run, tid)
    assert run("relay", "inbox")[0] == 0
    file, text = asked._results(rel)
    assert file["body"]["name"] == "answers.md" and text["body"]["update"]["kind"] == "result"
    assert asked._history(proj, tid).count("Result sent to Reports") == 1


def test_an_inbox_item_put_on_a_ticket_after_31_days_keeps_all_its_words(proj):
    mid = "m_words00000000001"
    lines = ["Please check the offer for Helvetia.", *(f"Point {n}: the detail of it" for n in range(2, 10))]
    placed._item(proj, mid, "\n".join(lines))  # kept in Chat: on no ticket yet
    (proj / ".orch" / "inbox-seen.json").write_text(json.dumps({mid: _at(31)}))
    assert relay.prune_inbox(proj) == 0
    tid = placed._ticket(proj, "The Helvetia offer")
    assert inbox_place.put(proj, mid, tid, how="agent", by="agent:tester")["put"] is True
    text = placed._chat_lines(proj, tid)[0]["text"]
    assert "\n".join(f"> {ln}" for ln in lines) in text


def test_a_message_nothing_needs_any_more_still_leaves(proj, run, rel):
    """The hand-over of a closed ticket, and an item whose words are on its ticket already."""
    handed.connect(run, rel)
    tid = handed._taken(proj, run, rel)
    handed._finish(proj, run, tid)
    assert run("relay", "inbox")[0] == 0  # the result goes back
    t = tickets.load(proj, tid)
    t["status"] = "done"
    tickets.save(proj, t)
    mid = "m_words00000000002"
    placed._item(proj, mid, "the csv download breaks")
    other = placed._ticket(proj, "Export to CSV fails")
    assert inbox_place.put(proj, mid, other, how="agent", by="agent:tester")["put"] is True
    (proj / ".orch" / "inbox-seen.json").write_text(
        json.dumps({**_seen(proj), handed.HAND_OVER: _at(31), mid: _at(31)})
    )
    assert relay.prune_inbox(proj) == 2
    assert not _file(proj, handed.HAND_OVER).exists() and not _file(proj, mid).exists()
    assert handed.HAND_OVER not in _seen(proj) and mid not in _seen(proj)
