"""A message the pull holds for a key and lets in after the refresh keeps its place in the relay's order
(ORCH-2966: a new browser's Allow was handled before the phone's command it answers and was lost)."""

from orch import msgtrust, net, relay

CMD = "m_cmd0000000000001"
DEC = "m_dec0000000000002"
OLD = "m_old0000000000000"


def _msg(mid, frm, at):
    return {"id": mid, "schema": "orch.msg/2", "from": frm, "to": "ws_abcdefghij", "created_at": at}


def _pull(monkeypatch, root, messages, held_ids, held_before=()):
    """Pull `messages`; those in held_ids are held as not_listed and the refresh lets them all in."""
    inbox = root / ".orch" / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    kept = {mid: None for mid in held_before}
    for mid in held_before:
        net.write_json(inbox / f"{mid}.json", _msg(mid, "ph_old0000000", "2026-12-03T21:40:00Z"), True)

    def check(r, m, now_ms=None, *, hold_unlisted=False, relay_ms=None):
        if m["id"] in held_ids:
            return msgtrust.Verdict("held", msgtrust.NOT_LISTED, m, m["from"])
        return msgtrust.Verdict("ok", "", m, m["from"])

    def hold(r, v):
        kept[v.message["id"]] = v.message

    def refresh(r):  # the new list vouches for every held key: they go to the inbox
        for mid, m in kept.items():
            if m is not None:
                net.write_json(inbox / f"{mid}.json", m, True)
        kept.clear()

    monkeypatch.setattr(msgtrust, "check_incoming", check)
    monkeypatch.setattr(msgtrust, "hold", hold)
    monkeypatch.setattr(msgtrust, "held", lambda r, peer=None: [{"id": k} for k in kept])
    monkeypatch.setattr(relay, "refresh", refresh)
    monkeypatch.setattr(relay, "_inbox_pages", lambda r, w: (messages, False))
    monkeypatch.setattr(relay, "_api", lambda *a, **k: (200, {}))
    monkeypatch.setattr(relay, "_journal", lambda r, ms: None)
    return relay._pull(root, 0)


def _order(saved, arrival):
    """The order relay.inbox handles a pull's messages in (its sort key, without the relay-state rule)."""
    key = lambda m: (m["id"] in arrival, arrival.get(m["id"], 0), m["id"])  # noqa: E731
    return [m["id"] for m in sorted(saved, key=key)]


def test_an_answer_held_for_its_key_is_handled_after_the_command_it_answers(tmp_path, monkeypatch):
    # the phone's command first, then the new browser's Allow (its key not listed at the last refresh)
    msgs = [
        _msg(CMD, "ph_phone00000", "2026-12-03T21:44:20Z"),
        _msg(DEC, "ph_browser000", "2026-12-03T21:44:34Z"),
    ]
    saved, arrival = _pull(monkeypatch, tmp_path, msgs, {DEC})
    assert {m["id"] for m in saved} == {CMD, DEC}
    assert arrival == {CMD: 0, DEC: 1}
    assert _order(saved, arrival) == [CMD, DEC]


def test_a_held_command_let_in_keeps_its_place_before_a_later_answer(tmp_path, monkeypatch):
    msgs = [
        _msg(CMD, "ph_phone00000", "2026-12-03T21:44:20Z"),
        _msg(DEC, "ph_browser000", "2026-12-03T21:44:34Z"),
    ]
    saved, arrival = _pull(monkeypatch, tmp_path, msgs, {CMD})
    assert arrival == {CMD: 0, DEC: 1}
    assert _order(saved, arrival) == [CMD, DEC]


def test_one_held_by_an_earlier_pull_still_goes_first(tmp_path, monkeypatch):
    msgs = [_msg(CMD, "ph_phone00000", "2026-12-03T21:44:20Z")]
    saved, arrival = _pull(monkeypatch, tmp_path, msgs, {CMD}, held_before=(OLD,))
    assert arrival == {CMD: 0} and OLD not in arrival  # not of this pull: handled before it, as before
    assert _order(saved, arrival) == [OLD, CMD]
