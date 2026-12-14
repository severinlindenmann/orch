"""ORCH-3722 (owner, 10 Dec: prune after 30 days): handled messages older than 30 days leave
inbox-seen.json and .orch/inbox together; newer ones, unhandled ones and entries without a readable time
stay."""

import json
from datetime import UTC, datetime, timedelta

from test_relay_client import connect

from orch import relay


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
