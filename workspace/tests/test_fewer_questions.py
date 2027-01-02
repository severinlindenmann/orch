"""ORCH-4722 (the owner picked the full version, 22 Dec 2026): fewer and clearer questions to the person.

Outdated questions leave by themselves, an answered one is not asked again, several steps fit in one won't-do
card, an answer names the phone it came from, and a helper hears when the ticket changed before it asked."""

import json
from datetime import datetime, timedelta

import pytest
from conftest import ensure_keys

from orch import history, review, runs, runs_live, tickets
from orch.errors import Refused


@pytest.fixture
def tk(proj, run):
    code, out, _ = run("ticket", "new", "Invoice export", "--json", "--by", "agent:x")
    assert code == 0
    tid = json.loads(out)["id"]
    for step in ("Write the export", "Test on Windows", "Test on Linux"):
        assert run("check", "add", tid, step, "--by", "agent:x")[0] == 0
    return proj, tid


def ask(run, tid, text="Which format?", options=("CSV", "XLSX"), *extra):
    args = [a for o in options for a in ("--option", o)]
    code, out, err = run("ask", tid, text, *args, *extra, "--by", "agent:x")
    assert code == 0, out + err
    return out


def questions(root, tid):
    return tickets.load(root, tid)["questions"]


def answer(root, tid, qid, text, **kw):
    return tickets.answer(root, tid, qid, text, "human:sam", "dashboard", **kw)


# ---- never ask again what is answered


def test_the_same_question_again_gives_the_answer_and_no_card(tk, run):
    root, tid = tk
    ask(run, tid)
    answer(root, tid, "q1", "CSV")
    before = tickets.load(root, tid)
    out = ask(run, tid, "which  format", ("xlsx", "CSV"))
    assert "Not asked again: q1" in out and "CSV" in out
    after = tickets.load(root, tid)
    assert len(after["questions"]) == 1 and after["status"] == before["status"]
    assert after["revision"] == before["revision"] and review.stack(root) == []


@pytest.mark.parametrize("said", ["Ask me tomorrow", "Neither, use JSON"])
def test_an_answer_in_own_words_does_not_stand(tk, run, said):
    root, tid = tk
    ask(run, tid)
    answer(root, tid, "q1", said)
    ask(run, tid)
    assert len(questions(root, tid)) == 2


def test_a_newer_answer_in_own_words_beats_an_older_pick(tk, run, monkeypatch):
    root, tid = tk
    ask(run, tid)
    answer(root, tid, "q1", "CSV")
    with monkeypatch.context() as m:
        m.setattr(tickets, "ANSWER_STANDS", 0)
        ask(run, tid)
    answer(root, tid, "q2", "Hold it")
    ask(run, tid)
    assert len(questions(root, tid)) == 3


def test_an_old_answer_or_a_repeat_asks_anew(tk, run, monkeypatch):
    root, tid = tk
    same = {"text": "Publish the post?", "options": ["Yes", "No"]}
    ask(run, tid, *same.values())
    answer(root, tid, "q1", "Yes")
    t = tickets.load(root, tid)
    assert tickets.standing_answer(root, t, same)["id"] == "q1"
    # a ticket on a schedule: the yes of the last run is not the yes of this one
    assert tickets.standing_answer(root, {**t, "ext": {"some-addon": {"recurring": True}}}, same) is None
    monkeypatch.setattr(tickets, "now", lambda: "2099-01-01T00:00:00Z")
    assert tickets.standing_answer(root, t, same) is None


def test_an_answer_dated_in_the_future_does_not_count(tk, run, monkeypatch):
    """ORCH-5070: an old yes given a later date must not count again."""
    root, tid = tk
    same = {"text": "Publish the post?", "options": ["Yes", "No"]}
    ask(run, tid, *same.values())
    answer(root, tid, "q1", "Yes")
    t = tickets.load(root, tid)
    at = t["questions"][0]["answered_at"]
    monkeypatch.setattr(tickets, "now", lambda: at)
    assert tickets.standing_answer(root, t, same)["id"] == "q1"
    t["questions"][0]["answered_at"] = "2099-01-01T00:00:00Z"
    assert tickets.standing_answer(root, t, same) is None


def test_an_answer_orch_cannot_prove_does_not_count(tk, run, monkeypatch):
    root, tid = tk
    same = {"text": "Publish the post?", "options": ["Yes", "No"]}
    ask(run, tid, *same.values())
    answer(root, tid, "q1", "Yes")
    t = tickets.load(root, tid)
    assert tickets.standing_answer(root, t, same)["id"] == "q1"
    monkeypatch.setattr(tickets.history, "shown_ticket", lambda _root, x: tickets.history._all_demoted(x))
    assert tickets.standing_answer(root, t, same) is None


@pytest.mark.parametrize(
    "change",
    [
        {"facts": ["Two pictures"]},
        {"because": "It is late"},
        {"if_wait": "It waits"},
        {"check": "c2"},
        {"checks": ["c1", "c2"]},
        {"answered_at": "now"},
    ],
)
def test_an_answer_the_sync_changed_does_not_stand(tk, run, change):
    """Issue 6374: with sync on, an old answer counts again only with the reasons, facts, steps and time it
    was given with on this computer. The proof of who answered did not cover them."""
    root, tid = tk
    ensure_keys(root)
    history.enable_sync(root, adopt=True)
    ask(run, tid, "Publish the post?", ("Yes", "No"), "--fact", "One picture")
    answer(root, tid, "q1", "Yes")
    same = {"text": "Publish the post?", "options": ["Yes", "No"], "facts": ["One picture"]}
    t = tickets.load(root, tid)
    assert tickets.standing_answer(root, t, same)["id"] == "q1"
    if "answered_at" in change:  # a second later than it was
        at = datetime.strptime(t["questions"][0]["answered_at"], "%Y-%m-%dT%H:%M:%SZ") - timedelta(seconds=1)
        change = {"answered_at": at.strftime("%Y-%m-%dT%H:%M:%SZ")}
    t["questions"][0].update(change)
    assert tickets.standing_answer(root, t, {**same, **change}) is None
    assert history.answer_proven(root, t, t["questions"][0])  # who answered what is proven as before


def test_an_answer_from_before_the_second_proof_stays_the_persons_and_is_asked_anew(tk, run, monkeypatch):
    root, tid = tk
    ensure_keys(root)
    history.enable_sync(root, adopt=True)
    same = {"text": "Publish the post?", "options": ["Yes", "No"]}
    ask(run, tid, *same.values())
    with monkeypatch.context() as m:  # what an older orch recorded
        m.setattr(history, "_answer_digests", lambda q: [history._digest("answers", q)])
        answer(root, tid, "q1", "Yes")
    t = tickets.load(root, tid)
    assert history.shown_ticket(root, t)["questions"][0]["answered_by"] == "human:sam"
    assert tickets.standing_answer(root, t, same) is None


def test_a_yes_never_covers_what_the_person_did_not_see(tk, run):
    root, tid = tk
    same = {"text": "Publish the post?", "options": ["Yes", "No"], "facts": ["One picture"]}
    ask(run, tid, same["text"], same["options"], "--fact", "One picture")
    answer(root, tid, "q1", "Yes")
    t = tickets.load(root, tid)
    assert tickets.standing_answer(root, t, same)["id"] == "q1"
    for new in (
        {"facts": ["Two pictures"]},
        {"because": "It is late"},
        {"if_wait": "It waits"},
        {"said": "m_1"},
    ):
        assert tickets.standing_answer(root, t, {**same, **new}) is None
    ask(run, tid, same["text"], ("Yes", "Tomorrow"))
    answer(root, tid, "q2", "Tomorrow")  # the newest answer to these words had other options
    assert tickets.standing_answer(root, tickets.load(root, tid), same) is None


def test_another_step_or_a_helpers_own_answer_asks_the_person(tk, run):
    root, tid = tk
    ask(run, tid, "Which format?", ("CSV", "XLSX"), "--check", "c1")
    answer(root, tid, "q1", "CSV")
    ask(run, tid, "Which format?", ("CSV", "XLSX"), "--check", "c2")
    assert len(questions(root, tid)) == 2
    tickets.answer(root, tid, "q2", "CSV", "agent:x", "cli")
    ask(run, tid, "Which format?", ("CSV", "XLSX"), "--check", "c2")
    assert len(questions(root, tid)) == 3


def test_another_helpers_question_is_not_replaced(tk, run):
    root, tid = tk
    ask(run, tid)
    tickets.ask(root, tid, "Which format?", ["CSV", "PDF"], None, "agent:y")
    assert [q["answer"] for q in questions(root, tid)] == [None, None]


def test_a_taken_back_question_can_be_asked_again(tk, run):
    root, tid = tk
    ask(run, tid)
    tickets.take_back(root, tid, "q1", "not now", "agent:x")
    ask(run, tid)
    assert questions(root, tid)[1]["answer"] is None


@pytest.mark.parametrize("said", ["Once", "Always", "No"])
def test_a_permission_is_asked_each_time(tk, run, said):
    """ORCH-4792: a one-time yes counts once, not for the next 12 hours."""
    root, tid = tk
    for n in (1, 2):
        out = ask(run, tid, "May I post it?", ("Once", "Always", "No"))
        assert f"Asked q{n}" in out and "Not asked again" not in out
        answer(root, tid, f"q{n}", said)


@pytest.mark.parametrize("said, asked", [("yes", 2), ("no", 1)])
def test_a_yes_that_changed_the_kind_counts_once(tk, run, said, asked):  # ORCH-4726, ORCH-4792
    root, tid = tk
    tickets.set_kind(root, tid, "draft", "human:sam")
    text = "Change the kind to Small bug?"
    ask(run, tid, text, ("yes", "no"))
    answer(root, tid, "q1", said)
    if said == "yes":
        assert tickets.kind(tickets.load(root, tid)) == "small_bug"
        tickets.set_kind(root, tid, "draft", "human:sam")  # the person changed it back
    ask(run, tid, text, ("yes", "no"))
    assert len(questions(root, tid)) == asked


@pytest.fixture
def phone(monkeypatch):
    """The phone question as `orch ask --phone` sends it, without a relay: (question id, previews, scope)."""
    from orch import addons, cli_clients, relay

    sent = []
    real = addons.active
    monkeypatch.setattr(addons, "active", lambda root, *a, **kw: {**dict.fromkeys(real(root)), "relay": None})
    monkeypatch.setattr(relay, "no_phone", lambda *a, **kw: False)
    monkeypatch.setattr(
        cli_clients,
        "send_phone_question",
        lambda root, tid, q, previews=None, scope=None: sent.append((q["id"], previews, scope)),
    )
    return sent


def test_a_yes_never_covers_a_preview_the_person_did_not_see(tk, run, phone, validate):
    root, tid = tk
    a, b = ("--phone", "--preview", "Yes=a_" + "a" * 12), ("--phone", "--preview", "Yes=a_" + "b" * 12)
    post = ("Publish the post?", ("Yes", "No"))
    ask(run, tid, *post)
    answer(root, tid, "q1", "Yes")
    assert "Not asked again: q1" in ask(run, tid, *post, "--phone")  # no preview: as any answered question
    ask(run, tid, *post, *a)
    answer(root, tid, "q2", "Yes")
    ask(run, tid, *post, *b)  # another preview
    answer(root, tid, "q3", "Yes")
    ask(run, tid, *post)  # the yes was to what the preview showed
    assert [(q["id"], q.get("previewed")) for q in questions(root, tid)] == [
        ("q1", None),
        ("q2", True),
        ("q3", True),
        ("q4", None),
    ]
    assert [(i, p) for i, p, _ in phone] == [("q2", [a[2]]), ("q3", [b[2]])]
    validate(tickets.load(root, tid))


@pytest.mark.parametrize(
    ("options", "permission"),
    [
        (("Allow once", "Always", "No"), True),
        (("Allow this task", "Decline"), True),
        (("Yes, just once", "No"), True),
        (("Allow once", "Deny"), True),
        (("Yes, just once", "Not now"), True),
        (("Allow once", "Cancel"), True),
        (("Allow once", "Allow daily"), True),
        (("Only this time", "No"), True),
        (("Yes, one-time", "No"), True),
        (("Einmal", "Immer", "Nein"), True),
        (("Einmalig erlauben", "Ablehnen"), True),
        (("Ja, nur dieses Mal", "Nein"), True),
        (("Nur diesmal", "Nein"), True),
        (("Yes", "Not this time"), False),
        (("Ja", "Nein"), False),
        (("Einmal", "Täglich", "Wöchentlich"), False),
        (("Once", "Daily", "Weekly"), False),
        (("Yes", "No"), False),
    ],
)
def test_which_questions_are_a_permission(options, permission):
    assert tickets._permission_question(options) is permission


def test_an_answer_stripped_of_its_preview_mark_does_not_count(tk, run, phone):
    root, tid = tk
    same = {"text": "Publish the post?", "options": ["Yes", "No"]}
    ask(run, tid, *same.values(), "--phone", "--preview", "Yes=a_" + "a" * 12)
    answer(root, tid, "q1", "Yes")
    q = questions(root, tid)[0]
    bare = {k: v for k, v in q.items() if k != "previewed"}
    assert tickets.history._digest("answers", q) != tickets.history._digest("answers", bare)


def test_a_plain_ask_does_not_wait_on_an_open_preview(tk, run, phone):
    root, tid = tk
    post = ("Publish the post?", ("Yes", "No"))
    ask(run, tid, *post, "--phone", "--preview", "Yes=a_" + "a" * 12)
    ask(run, tid, *post)
    q1, q2 = questions(root, tid)
    assert q1["taken_back"] and q2["answer"] is None and "previewed" not in q2


def test_an_open_question_with_another_preview_makes_room(tk, run, phone):
    root, tid = tk
    post = ("Publish the post?", ("Yes", "No"), "--phone", "--preview")
    ask(run, tid, *post, "Yes=a_" + "a" * 12)
    ask(run, tid, *post, "Yes=a_" + "b" * 12)
    q1, q2 = questions(root, tid)
    assert q1["taken_back"] and q2["answer"] is None and [i for i, *_ in phone] == ["q1", "q2"]


def test_a_scope_is_asked_each_time(tk, run, phone):
    root, tid = tk
    for n, scope in enumerate(("this post", "every post"), 1):
        ask(run, tid, "May I post it?", ("Once", "Always", "No"), "--phone", "--scope", scope)
        answer(root, tid, f"q{n}", "Once")
    assert [s for *_, s in phone] == ["this post", "every post"]


# ---- outdated questions leave by themselves


def test_a_finished_step_takes_its_question_back(tk, run):
    root, tid = tk
    ask(run, tid, "Which format?", ("CSV", "XLSX"), "--check", "c1")
    ask(run, tid, "Which colour?", ("Red", "Blue"))
    assert run("check", "done", tid, "c1", "--note", "wrote it", "--by", "agent:x")[0] == 0
    q1, q2 = questions(root, tid)
    assert q1["taken_back"]["reason"] == tickets.STEP_FINISHED and q2["answer"] is None
    t = tickets.load(root, tid)
    assert t["status"] == "waiting" and t["waiting_on"] == {"kind": "question", "ref": "q2"}


def test_finishing_a_task_says_which_question_it_took_back(tk, run):
    _, tid = tk
    ask(run, tid, "Which format?", ("CSV", "XLSX"), "--check", "c1")
    code, out, _ = run("check", "done", tid, "c1", "--note", "wrote it", "--by", "agent:x")
    assert code == 0
    assert 'Question q1 ("Which format?") was taken back' in out and "Still needed?" in out
    code, out, _ = run("check", "done", tid, "c2", "--note", "tested", "--by", "agent:x")
    assert code == 0 and "taken back" not in out  # said once, by the command that did it


def test_wont_do_says_which_question_it_took_back(tk, run):
    _, tid = tk
    ask(run, tid, "Which Windows?", ("10", "11"), "--check", "c2")
    code, out, err = run("check", "wont-do", tid, "c2", "--by", "human:sam")
    assert code == 0, out + err
    assert 'Question q1 ("Which Windows?") was taken back' in out


def test_asking_on_a_task_says_when_the_question_goes(tk, run):
    _, tid = tk
    out = ask(run, tid, "Which format?", ("CSV", "XLSX"), "--check", "c1")
    assert "taken back by itself once c1 is finished" in out
    assert "taken back" not in ask(run, tid, "Which colour?", ("Red", "Blue"))


def test_the_last_question_gone_ends_the_wait(tk, run):
    root, tid = tk
    ask(run, tid, "Which format?", ("CSV", "XLSX"), "--check", "c1")
    run("check", "done", tid, "c1", "--note", "wrote it", "--by", "agent:x")
    t = tickets.load(root, tid)
    assert t["status"] != "waiting" and t["waiting_on"] is None and review.stack(root) == []


def test_the_same_question_with_other_answers_replaces_the_open_one(tk, run):
    root, tid = tk
    ask(run, tid)
    ask(run, tid, "Which format?", ("CSV", "PDF"))
    q1, q2 = questions(root, tid)
    assert q1["taken_back"]["reason"] == tickets.ASKED_AGAIN and q2["answer"] is None
    assert tickets.load(root, tid)["waiting_on"]["ref"] == "q2" and len(review.stack(root)) == 1


# ---- several steps in one won't-do card

BOTH = "Mark steps c2 and c3 as won't do?"
WONT = ("yes", "No, run them in CI")


def test_one_yes_marks_every_step(tk, run):
    root, tid = tk
    ask(run, tid, BOTH, WONT, "--check", "c2", "--check", "c3")
    (card,) = review.stack(root)
    assert "Test on Windows" in card["about"] and "Test on Linux" in card["about"]
    answer(root, tid, "q1", "yes")
    assert [c.get("wont_do", False) for c in tickets.load(root, tid)["checklist"]] == [False, True, True]


def test_the_card_says_what_the_steps_are(tk, run):
    root, tid = tk
    ask(run, tid, BOTH, WONT, "--check", "c2", "--check", "c3")
    assert questions(root, tid)[0]["facts"] == ["c2: Test on Windows", "c3: Test on Linux"]
    answer(root, tid, "q1", WONT[1])
    assert "Not asked again" in ask(run, tid, BOTH, WONT, "--check", "c2", "--check", "c3")
    for n in range(3):
        run("check", "add", tid, f"Step {n} " + "x" * 90, "--by", "agent:x")
    names = tickets._step_names(tickets.load(root, tid), ["c1", "c2", "c3", "c4", "c5", "c6"])
    assert len(names) == tickets.FACTS_MAX and all(len(x) <= tickets.BECAUSE_MAX for x in names)
    ask(run, tid, "Mark step c1 as won't do?", WONT, "--check", "c1", "--fact", "Too late for it")
    assert questions(root, tid)[-1]["facts"] == ["Too late for it"]


def test_the_review_card_marks_every_step_too(tk, run):
    root, tid = tk
    ask(run, tid, BOTH, WONT, "--check", "c2", "--check", "c3")
    review.decide(root, tid, "q1", "ok", "yes", by="human:sam", via="dashboard")
    assert [c.get("wont_do", False) for c in tickets.load(root, tid)["checklist"]] == [False, True, True]


def test_a_no_marks_none_and_a_finished_step_is_left_alone(tk, run):
    root, tid = tk
    ask(run, tid, BOTH, WONT, "--check", "c2", "--check", "c3")
    run("check", "done", tid, "c2", "--note", "ran it", "--by", "agent:x")
    assert questions(root, tid)[0]["answer"] is None  # c3 still needs the answer
    answer(root, tid, "q1", "yes")
    c2, c3 = tickets.load(root, tid)["checklist"][1:]
    assert c2["done"] and not c2.get("wont_do") and c3["wont_do"]
    ask(run, tid, "Mark step c1 as won't do?", WONT, "--check", "c1")
    answer(root, tid, "q2", WONT[1])
    assert not tickets.load(root, tid)["checklist"][0].get("wont_do")


def test_a_step_named_by_its_plain_number_counts_too(tk, run):
    root, tid = tk
    ask(run, tid, "Mark step 2 as won't do?", WONT, "--check", "2")
    answer(root, tid, "q1", "yes")
    assert tickets.load(root, tid)["checklist"][1]["wont_do"]
    ask(run, tid, "Which format?", ("CSV", "XLSX"), "--check", "3")
    run("check", "done", tid, "c3", "--note", "ran it", "--by", "agent:x")
    assert questions(root, tid)[-1]["taken_back"]


def test_a_removed_step_keeps_the_answer_and_marks_the_others(tk, run):
    root, tid = tk
    ask(run, tid, BOTH, WONT, "--check", "c2", "--check", "c3")
    run("check", "remove", tid, "c2", "--by", "agent:x")
    answer(root, tid, "q1", "yes")
    assert questions(root, tid)[0]["answer"] == "yes"
    assert [(c["id"], c.get("wont_do", False)) for c in tickets.load(root, tid)["checklist"]] == [
        ("c1", False),
        ("c3", True),
    ]


def test_several_steps_only_in_the_exact_words(tk, run):
    root, tid = tk
    for text in ("Mark step c2 as won't do?", "Which format?", "Mark steps c2 and c1 as won't do?"):
        with pytest.raises(Refused, match="Mark steps c2 and c3 as won't do"):
            tickets.ask(root, tid, text, list(WONT), None, "agent:x", check=["c2", "c3"])
    assert questions(root, tid) == []


def test_the_steps_are_part_of_what_the_person_was_shown():
    q = {"id": "q1", "text": BOTH, "options": list(WONT), "check": "c2", "checks": ["c2", "c3"]}
    assert tickets.question_digest(q) != tickets.question_digest({**q, "checks": ["c2", "c1"]})


# ---- the name of the phone


def test_an_answer_names_the_phone(tk, run):
    root, tid = tk
    ask(run, tid)
    with tickets.answered_on("Viki iPhone"):
        tickets.answer(root, tid, "q1", "CSV", "human:sam", "phone")
    q = questions(root, tid)[0]
    assert q["device"] == "Viki iPhone"
    assert "(human:sam, on Viki iPhone)" in run("ticket", "show", tid)[1]
    assert "Viki iPhone" in runs_live._answer_words(root, tid, q)


@pytest.mark.parametrize(
    ("by", "via", "name"),
    [
        ("human:Viki_iPhone", "phone", "Viki iPhone"),
        ("human:sam", "dashboard", "Viki iPhone"),
        ("human:sam", "phone", None),
    ],
)
def test_no_phone_name_where_it_says_nothing(tk, run, by, via, name):
    root, tid = tk
    ask(run, tid)
    with tickets.answered_on(name):
        tickets.answer(root, tid, "q1", "CSV", by, via)
    assert "device" not in questions(root, tid)[0]


# ---- the ticket changed


def test_a_helper_hears_that_the_person_wrote_before_it_asked(tk, run, monkeypatch):
    root, tid = tk
    monkeypatch.setattr(
        runs, "unread_for_finish", lambda r, t: [{"by": "human:sam", "text": "Use CSV", "at": "x"}]
    )
    out = ask(run, tid)
    assert "the ticket changed before you asked" in out and "--take-back q1" in out
    monkeypatch.setattr(runs, "unread_for_finish", lambda r, t: [])
    assert "the ticket changed before you asked" not in ask(run, tid, "Which colour?", ("Red", "Blue"))


def test_new_words_name_the_questions_asked_before_them(tk, run):
    root, tid = tk
    ask(run, tid)
    late = [{"by": "human:sam", "at": "2099-01-01T00:00:00Z", "text": "Use CSV"}]
    said = runs_live._still_open(root, tid, late)
    assert "q1: Which format?" in said and "--take-back" in said
    assert runs_live._still_open(root, tid, [{**late[0], "at": "2020-01-01T00:00:00Z"}]) == ""
    assert runs_live._still_open(root, tid, [{**late[0], "by": "agent:y"}]) == ""
    answer(root, tid, "q1", "CSV")
    assert runs_live._still_open(root, tid, late) == ""


def test_a_paired_phone_gives_its_name_through_the_relay(tk, run):
    """The whole way: the phone's own label says who, this workspace's phone list says which phone."""
    from orch import net, relay

    root, tid = tk
    ask(run, tid)
    d = root / ".agents" / "skills" / "orch-relay"
    d.mkdir(parents=True, exist_ok=True)
    phone = {"id": "ph_a1b2c3d4e5", "name": "Viki\u202e iPhone"}
    (d / "workspaces.json").write_text(json.dumps({"workspaces": [], "phones": [phone]}))
    digest = tickets.question_digest(questions(root, tid)[0])
    net.secrets_dir(root).mkdir(parents=True, exist_ok=True)
    asked = {"to": "phones", "ticket": tid, "question_id": "q1", "question_digest": digest}
    relay._asked_path(root).write_text(json.dumps({"m_q": asked}))
    body = {"question_id": "q1", "answer": "CSV", "answered_by": "human:sam"}
    msg = {"id": "m_a", "type": "answer", "from": phone["id"], "reply_to": "m_q", "body": body}
    said, where = relay._apply_answer(root, msg)
    assert where == tid, said
    q = questions(root, tid)[0]
    assert (q["answer"], q["answered_by"], q["device"]) == ("CSV", "human:sam", "Viki iPhone")
