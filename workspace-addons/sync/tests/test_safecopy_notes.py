"""ORCH-6791: the encrypted copy carries what orch refused or holds for the person, so it stays so after a restore."""

# ruff: noqa: F401, F811 - pytest takes the fixtures imported from test_safecopy by their names

import json

import pytest
from orch import sandbox, startnote, tickets
from test_safecopy import DAY, NOW, content, empty, made, work

from orch_sync import cli, repo, safecopy

ME = "human:tester"
PULL = "https://github.com/acme/site/pull/12"


@pytest.fixture(autouse=True)
def person(monkeypatch):
    monkeypatch.setattr(tickets, "agent_tool", lambda *a: None)


def _on(root, value="on"):
    sandbox.set_value(root, "sandbox.mode", value, True)


def _edit(root, tid, change):
    """As a helper does: past orch, straight into the file."""
    p = tickets.ticket_path(root, tid)
    t = json.loads(p.read_text(encoding="utf-8"))
    change(t)
    p.write_text(json.dumps(t), encoding="utf-8")


def _forge(root, tid, qid):
    said = {"answer": "Yes", "answered_by": ME, "via": "cli", "answered_at": tickets.now(), "person": True}
    _edit(root, tid, lambda t: next(q for q in t["questions"] if q["id"] == qid).update(said))


def _ask(root, tid, text):
    return tickets.ask(root, tid, text, ["Yes", "No"], None, "agent:claude")[1]["id"]


def _counts(root, tid):
    return {q["id"]: startnote.answer_here(root, tid, q) for q in tickets.load(root, tid)["questions"]}


def _restore(work, empty, now=NOW):
    _, code = made(work, now)
    safecopy.restore(empty, work[2], code)


def _merge_card(root, tid, qid, at, answer=None):
    q = {"id": qid, "text": "Merge?", "options": ["Merge", "Send back"], "kind": "decision", "answer": answer}
    q |= {"action": {"merge": PULL}, "card": {"kind": "link", "open": PULL, "ok_label": "Merge"}}
    if answer:
        q |= {"answered_by": ME, "answered_at": at, "via": "dashboard", "person": True}
    startnote.cards_made(root, [q])
    startnote.answered(root, tid, [q] if answer else [])
    _edit(root, tid, lambda t: t["questions"].append(q))


@pytest.fixture
def ticket(work):
    root = work[0]
    tid = tickets.create(root, "Newsletter", ME)["id"]
    return root, tid, _ask(root, tid, "Real?"), _ask(root, tid, "Forged?")


@pytest.mark.parametrize("off_before_the_copy", [False, True])
def test_a_refused_answer_stays_refused_and_a_real_one_counts(work, empty, ticket, off_before_the_copy):
    root, tid, real, forged = ticket
    _on(root)
    tickets.answer(root, tid, real, "Yes", ME, "dashboard")
    _forge(root, tid, forged)
    want = {real: True, forged: False}
    if off_before_the_copy:
        _on(root, "off")
        later = _ask(root, tid, "Later?")  # given while it is off: orch notes none of these, and it counts
        tickets.answer(root, tid, later, "Yes", ME, "dashboard")
        want[later] = True
    assert _counts(root, tid) == want
    _restore(work, empty)
    assert _counts(empty, tid) == want
    _on(empty)
    assert _counts(empty, tid) == want
    _on(empty, "off")
    assert _counts(empty, tid) == want


def test_orch_6912_a_ticket_that_comes_back_on_the_second_run_keeps_its_refused_answer(work, empty, ticket):
    """Its file was missing at the restore; since then the sandbox was on and off, which takes in what stands here."""
    root, tid, real, forged = ticket
    _on(root)
    tickets.answer(root, tid, real, "Yes", ME, "dashboard")
    _forge(root, tid, forged)
    target, code = made(work)
    part = safecopy._part(target, safecopy.Box(code).name(tickets.ticket_path(root, tid).read_bytes()))
    blob = part.read_bytes()
    part.unlink()
    safecopy.restore(empty, work[2], code, rest=True)
    assert not tickets.ticket_path(empty, tid).exists()
    startnote._answers_change(empty, dict.clear)  # what orch noted for the ticket is gone by now
    _on(empty)
    _on(empty, "off")
    part.write_bytes(blob)
    assert safecopy.restore(empty, work[2], code)["tickets"] == 1
    _on(empty)
    assert _counts(empty, tid) == {real: True, forged: False}


def test_it_stays_refused_in_the_copy_of_the_copy_and_when_nothing_changed_since_the_last_day(
    work, empty, ticket, tmp_path
):
    root, tid, real, forged = ticket
    tickets.answer(root, tid, real, "Yes", ME, "dashboard")
    _on(root)
    _forge(root, tid, forged)
    made(work)
    _restore(work, empty, NOW + DAY)
    (tmp_path / "disk").mkdir()
    (tmp_path / "third/.orch").mkdir(parents=True)
    _restore((empty, None, tmp_path / "disk"), tmp_path / "third")
    _on(tmp_path / "third")
    assert _counts(tmp_path / "third", tid) == {real: True, forged: False}


def test_a_changed_question_of_orch_stays_refused(work, empty, ticket):
    root, tid, *_ = ticket
    _on(root)
    request = {"who": "Reports", "title": "For Reports", "to": "ws_host00001"}
    card = {"kind": "relay:answer", "request": request}
    qid = tickets.ask(root, tid, "Send it?", ["Yes", "No"], None, "agent:orch", **card)[1]["id"]
    _edit(root, tid, lambda t: t["questions"][-1].update(text="Send all?"))
    _restore(work, empty)
    for value in ("off", "on"):
        _on(empty, value)
        with pytest.raises(startnote.Refused, match="changed"):
            tickets.answer(empty, tid, qid, "Yes", ME, "dashboard")


@pytest.mark.parametrize("hide", [False, True])
def test_a_send_back_a_helper_took_out_still_ends_the_older_merge(work, empty, ticket, hide):
    root, tid, *_ = ticket
    other = tickets.create(root, "Second", ME)["id"]
    _on(root)
    _merge_card(root, tid, "q8", "2026-12-20T10:00:00Z", "Merge")
    _merge_card(root, other, "q9", "2026-12-21T10:00:00Z", "Send back")
    _edit(root, other, lambda t: t.update(general=True) if hide else t["questions"].pop())
    lost = [(PULL, "2026-12-21T10:00:00Z")]
    assert startnote.lost_merges(root, tickets.list_all(root)) == lost
    _restore(work, empty)
    for value in ("off", "on"):
        _on(empty, value)
        assert startnote.lost_merges(empty, tickets.list_all(empty)) == lost
    assert _counts(empty, tid)["q8"]


def test_a_pull_request_stays_held_for_the_person(work, empty, ticket):
    root, tid, *_ = ticket
    _on(root)
    _merge_card(root, tid, "q9", None)
    _edit(root, tid, lambda t: t["questions"].pop())
    _restore(work, empty)
    for value in ("off", "on"):
        _on(empty, value)
        assert startnote.carded(empty) == {"acme/site#12"}


def test_an_answer_orch_acted_on_is_not_acted_on_again(work, empty, ticket):
    root, tid, real, _ = ticket
    _on(root)
    tickets.answer(root, tid, real, "Yes", ME, "dashboard")
    assert startnote.answer_used(root, tid, real)
    _restore(work, empty)
    _on(empty)
    q = tickets.load(empty, tid)["questions"][0]
    assert startnote.was_used(empty, tid, q) and startnote.answer_here(empty, tid, q)


def test_a_second_question_with_the_same_id_does_not_hide_that_it_was_acted_on(work, empty, ticket):
    root, tid, real, _ = ticket
    _on(root)
    tickets.answer(root, tid, real, "Yes", ME, "dashboard")
    startnote.answer_used(root, tid, real)
    _edit(root, tid, lambda t: t["questions"].append({**t["questions"][0], "answer": "No"}))
    _restore(work, empty)
    _on(empty)
    noted = startnote._answers(empty)[tid]
    assert noted[startnote.REFUSED]["sums"]  # the second one
    assert not startnote.answer_here(empty, tid, tickets.load(empty, tid)["questions"][-1])
    assert startnote._answers(root)[tid][real]["used"] and noted[real]["used"]


def test_a_ticket_whose_name_only_orchs_list_takes_is_noted_too(work, empty, ticket):
    root, tid, _, forged = ticket
    _on(root)
    _forge(root, tid, forged)
    t = tickets.load(root, tid) | {"id": "t_ABC"}
    (root / ".orch/tickets/t_ABC.json").write_text(json.dumps(t), encoding="utf-8")
    _restore(work, empty)
    _on(empty)
    q = next(
        q for t in tickets.list_all(empty) if t["id"] == "t_ABC" for q in t["questions"] if q["id"] == forged
    )
    assert not startnote.answer_here(empty, "t_ABC", q)


def test_a_result_goes_only_to_the_workspace_that_asked(work, empty, ticket):
    root, tid, *_ = ticket
    _on(root)
    startnote.note_wait(root, tid, startnote.REQUEST, to="ws_real")
    _edit(root, tid, lambda t: t.update(ext={"relay": {"from": "ws_other"}}))
    _restore(work, empty)
    _on(empty)
    assert startnote.goes_to(empty, tid, "ws_real") and not startnote.goes_to(empty, tid, "ws_other")


def test_a_replaced_answer_orch_acted_on_does_not_count_again(work, empty, ticket):
    root, tid, real, _ = ticket
    _on(root)
    tickets.answer(root, tid, real, "Yes", ME, "dashboard")
    startnote.answer_used(root, tid, real)
    startnote._answers_change(root, lambda mine: mine[tid][real].update(over=True))
    assert not _counts(root, tid)[real]
    _restore(work, empty)
    _on(empty)
    assert not _counts(empty, tid)[real]


def test_what_orch_asked_counts_after_a_damaged_note_was_deleted(work, empty, ticket):
    root, tid, *_ = ticket
    _on(root)
    card = {
        "kind": "relay:answer",
        "request": {"who": "Reports", "title": "For Reports", "to": "ws_host00001"},
    }
    qid = tickets.ask(root, tid, "Send it?", ["Yes", "No"], None, "agent:orch", **card)[1]["id"]
    startnote._file().with_name(startnote.ANSWERS).unlink()
    _restore(work, empty)
    _on(empty)
    tickets.answer(empty, tid, qid, "Yes", ME, "dashboard")


def test_a_sandbox_turned_on_while_the_copy_is_made_ends_no_merge(work, empty, ticket, monkeypatch):
    root, tid, *_ = ticket
    _merge_card(root, tid, "q9", "2026-12-20T10:00:00Z", "Merge")
    real, went = safecopy._send, []

    def send(*a):
        if not went:
            went.append(1)
            _on(root)
        return real(*a)

    monkeypatch.setattr(safecopy, "_send", send)
    _restore(work, empty)
    _on(empty)
    assert went and _counts(empty, tid)["q9"]


def test_an_odd_ticket_file_never_stops_the_copy(work, ticket):
    root, tid, *_ = ticket
    relay = {"relay": {"message": "m_1", "from": "ws_a"}}
    _edit(root, tid, lambda t: t.update(status="done", ext=relay, checklist=[{"id": "c1", "evidence": 5}]))
    _on(root)
    made(work)
    assert safecopy.status(root)["last_ok"] and not safecopy.status(root)["last_error"]


def test_a_ticket_orch_cannot_judge_is_left_out_and_the_others_keep_their_notes(
    work, empty, ticket, monkeypatch
):
    root, tid, _, forged = ticket
    odd = tickets.create(root, "Odd", ME)["id"]
    asked = _ask(root, odd, "Forged too?")
    _on(root)
    _forge(root, tid, forged)
    _forge(root, odd, asked)
    real = startnote._values

    def values(root, t, *a):
        if t["id"] == odd:
            raise TypeError("odd")
        return real(root, t, *a)

    with monkeypatch.context() as m:
        m.setattr(startnote, "_values", values)
        made(work)
    assert f"{odd}.json" in safecopy.status(root)["left_out_names"]
    safecopy.restore(empty, work[2], safecopy.recovery_code(root))
    _on(empty)
    assert not _counts(empty, tid)[forged] and not tickets.ticket_path(empty, odd).exists()


def test_a_held_ticket_keeps_the_notes_of_the_version_that_stays_in_the_copy(
    work, empty, ticket, monkeypatch
):
    """ORCH-6783: another program holds the file shut, so the copy keeps the version before, forged answer too."""
    root, tid, real, forged = ticket
    _on(root)
    tickets.answer(root, tid, real, "Yes", ME, "dashboard")
    _forge(root, tid, forged)
    made(work)
    before = safecopy.status(root)["left_out_names"]
    _edit(root, tid, lambda t: t["questions"].pop())
    send = safecopy._send

    def held(box, target, path, have, seen=None):
        if path.stem != tid:
            return send(box, target, path, have, seen)
        seen.append(path.read_bytes()[:9])
        raise PermissionError(13, "held", str(path))

    monkeypatch.setattr(safecopy, "_send", held)
    result = safecopy.run(root, NOW + DAY)
    assert result["held_names"] == [f"{tid}.json"] and result["last_error"] is None
    assert result["left_out_names"] == before
    safecopy.restore(empty, work[2], safecopy.recovery_code(root))
    _on(empty)
    assert _counts(empty, tid) == {real: True, forged: False}


def test_what_the_copy_says_wins_over_an_older_note_of_the_same_folder(empty):
    key = startnote.ASKED + "q1"
    startnote._answers_change(empty, lambda mine: mine.update(t_abc123={key: {"value": "a"}, "+plan": {}}))
    startnote.from_copy(empty, {"answers": {"t_abc123": {key: {"refused": "b"}}}})
    assert startnote._answers(empty)["t_abc123"] == {key: {"refused": "b"}, "+plan": {}}


def test_a_copy_never_makes_anything_count(empty):
    """Whatever stands in it: only what holds something back is taken in."""
    notes = {
        "q1": {"sum": "x"},
        "q2": {"sum": "x", "merge": PULL, "at": ""},
        startnote.ASKED + "q3": {"value": "x"},
        startnote.DONE: {"value": "x", "sent": True},
    }
    startnote.from_copy(empty, {"answers": {"t_abc123": notes, startnote.ALL: {startnote.NOTED: {}}}})
    assert startnote._answers(empty) == {}


def test_notes_nobody_can_read_are_said_in_the_status_and_by_the_restore(
    work, empty, ticket, monkeypatch, capsys
):
    root, _, folder = work
    _on(root)
    answers = startnote._file().with_name(startnote.ANSWERS)
    good = answers.read_bytes()
    answers.write_text("{", encoding="utf-8")
    _, code = made(work)
    status = safecopy.status(root)
    assert status["last_ok"] and "notes" in status["last_error"]
    before = content(empty)
    answers.write_bytes(good)
    import io

    monkeypatch.setattr("sys.stdin", io.StringIO(code + "\n"))
    assert before == {} and cli.main(["--dir", str(empty), "copy", "restore", str(folder)]) == 0
    assert "does not say which answers orch refused" in capsys.readouterr().out


def test_a_restore_that_cannot_write_the_notes_down_restores_nothing(work, empty, ticket):
    root, tid, _, forged = ticket
    _on(root)
    _forge(root, tid, forged)
    _, code = made(work)
    answers = startnote._file().with_name(startnote.ANSWERS)
    answers.write_text("{", encoding="utf-8")
    with pytest.raises(repo.Refused, match="Nothing was restored"):
        safecopy.restore(empty, work[2], code)
    assert content(empty) == {} and answers.read_text(encoding="utf-8") == "{"


def test_a_copy_made_before_the_notes_were_in_it_restores_as_before(work, empty, monkeypatch):
    lock = safecopy.Box.lock

    def old(self, data, label):
        import zlib

        if label.endswith(".orchcopy"):
            doc = json.loads(zlib.decompress(data))
            del doc["notes"]
            data = zlib.compress(json.dumps(doc).encode())
        return lock(self, data, label)

    monkeypatch.setattr(safecopy.Box, "lock", old)
    _, code = made(work)
    r = safecopy.restore(empty, work[2], code)
    assert content(empty) == work[1] and not r["no_notes"]
