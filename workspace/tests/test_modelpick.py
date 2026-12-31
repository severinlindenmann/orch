"""ORCH-49: orch picks Sonnet or Opus for a ticket's helper before it starts; a person can change it.
ORCH-4716: every ticket starts on Sonnet; Opus needs a fact of the plan (never a word in the text), or a move
up (the helper, or two failed checks).
ORCH-257: Haiku and Fable are a person's choice only (orch never picks them); a Fable ticket works the drafts
way."""

import json
import os
import subprocess
from pathlib import Path

import pytest

from orch import adapters, modelpick, runs, tickets
from orch.errors import Refused


def _t(title, **kw):
    return {"id": "t_abcdef", "title": title, **kw}


def _steps(todo, done=0, declined=0):
    rows = [{} for _ in range(todo)] + [{"done": True}] * done + [{"wont_do": True}] * declined
    return [{"id": f"c{n}", "text": "x", **r} for n, r in enumerate(rows, 1)]


_DRAFT = {"name": "draft", "by": "agent:x"}


@pytest.mark.parametrize(
    "ticket",
    [
        _t("Fix a typo on the Home page"),
        _t("Fix a typo", note="The relay refuses tokens after a restart"),
        _t("App crashes on start"),
        _t("Make the login safer"),
        _t("Something with the inbox"),  # unclear is no reason for the big model
        _t("Design the new phone screen"),  # a word; the helper judges its plan and moves it up
        _t("Fix the label", note="1. this\n2. that\n3. more"),
        _t("Fix the label", note="and more " * 80),
        _t("Fix the label", parent="t_parent1"),
        _t("Fix the label", ext={"usage": {"x": 1}}),
        _t("Fix the label", kind={"name": "feature", "by": "agent:x"}),
        _t("Fix the label", checklist=_steps(modelpick.PARTS - 1)),
        _t("Fix the label", checklist=_steps(2, done=9, declined=3)),  # only open tasks count
        _t("Fix the label", epic=False),
        # ORCH-5545: an epic's helper only sets tickets going (each has its own helper), so it starts small
        _t("Fix the label", epic=True),
    ],
)
def test_a_ticket_starts_small(ticket):
    assert modelpick.pick(ticket) == ("sonnet", modelpick.SMALL_FIRST)


@pytest.mark.parametrize(
    "ticket,why",
    [
        (_t("Fix a typo", kind=_DRAFT), "its kind of work is a draft or design"),
        (_t("Fix a typo", epic=True, kind=_DRAFT), "its kind of work is a draft or design"),
        (_t("Fix a typo", epic=True, checklist=_steps(modelpick.PARTS)), "its plan has 8 open tasks"),
        (_t("Fix a typo", checklist=_steps(modelpick.PARTS, done=2)), "its plan has 8 open tasks"),
        (_t("Fix a typo", checklist=_steps(11)), "its plan has 11 open tasks"),
    ],
)
def test_the_big_model_needs_a_fact_of_the_plan_and_the_reason_names_it(ticket, why):
    assert modelpick.pick(ticket) == ("opus", why)


_FIXTURE = Path(__file__).parent / "fixtures" / "modelpick_tickets.json"
_REAL = json.loads(_FIXTURE.read_text(encoding="utf-8"))


@pytest.mark.parametrize("row", _REAL, ids=[r["ticket"] for r in _REAL])
def test_pick_on_real_tickets(row):
    """ORCH-4716: real ticket texts, most of which got Opus for a word or a plan that was not there (`was` =
    the reason shown then). Each starts small, also under a parent; the reason says nothing of the text."""
    t = {"id": "t_abcdef", "title": row["title"], "note": row["note"], "parent": "t_parent1"}
    name, why = modelpick.pick(t)
    assert (name, why) == (row["want"], modelpick.SMALL_FIRST)
    # the same ticket as a real draft: the big model, for that reason and no word
    assert modelpick.pick({**t, "kind": _DRAFT}) == ("opus", "its kind of work is a draft or design")


def _start_text(proj, tid, **kw):
    return runs.plan(proj, tid, agent=kw.pop("agent", "claude"), mode="oneshot", **kw)["argv"][-1]


def test_a_small_start_tells_the_helper_to_judge_its_plan(proj):
    t = tickets.create(proj, "Make the login safer", "human:t")
    text = _start_text(proj, t["id"])
    assert "You start on the small model" in text and f"orch ticket model {t['id']} up --why" in text
    tickets.move_up(proj, t["id"], "the plan changes who may sign in", "agent:claude")
    assert "You start on the small model" not in _start_text(proj, t["id"])  # on Opus now


def test_no_such_line_when_it_would_not_be_true(proj):
    mine = tickets.create(proj, "Make the login safer", "human:t")
    tickets.set_model(proj, mine["id"], "sonnet", "human:severin")  # the person's choice stays
    assert "You start on the small model" not in _start_text(proj, mine["id"])
    other = tickets.create(proj, "Fix a typo", "human:t")  # a tool without models gets no pick and no line
    assert "You start on the small model" not in _start_text(proj, other["id"], agent="codex")
    small = {"name": "sonnet", "by": "orch"}
    assert modelpick.start_line(_t("x", model=small))
    assert not modelpick.start_line(_t("x", model={**small, "start": {"name": "opus", "by": "this start"}}))
    big = {"name": "opus", "by": "orch", "start": {"name": "sonnet", "by": "usage"}}
    assert not modelpick.start_line(_t("x", model=big))  # it is on Opus already: "up" would change nothing
    assert not modelpick.start_line(_t("x", model=small, model_hint="small"))  # orch's own routine ticket
    assert not modelpick.start_line(_t("x", model=small, epic=True))  # an epic writes no plan to judge
    ruled = _t("x", model=small, kind={"name": "small_bug", "by": "agent:x"})
    assert modelpick.start_line(ruled, {"bug": "sonnet"})
    assert not modelpick.start_line(ruled, {"small_bug": "sonnet"})  # the person's rule for this kind stays


def test_a_plan_that_grew_moves_the_next_start_up(proj):
    tid = _sonnet_ticket(proj)
    for n in range(modelpick.PARTS):
        tickets.check_add(proj, tid, f"Part {n}", "agent:claude")
    assert runs.plan(proj, tid, agent="claude", mode="live", hooks_file="h.json")["model"] == "opus"
    assert modelpick.why(tickets.load(proj, tid)) == "its plan has 8 open tasks"


def _draft(proj, title="Design the new phone screen"):
    """A ticket whose kind of work is a draft or design: orch picks Opus."""
    t = tickets.create(proj, title, "human:t")
    return tickets.apply_op(proj, t["id"], lambda x: x.update(kind=dict(_DRAFT)), by="agent:x")[0]


def test_the_ticket_says_in_one_line_why(proj, run):
    t = _draft(proj, "Make a new mockup of focus mode")
    runs.plan(proj, t["id"], agent="claude", mode="live", hooks_file="h.json")
    t = tickets.load(proj, t["id"])
    assert modelpick.why(t) == "its kind of work is a draft or design"
    assert f"Model: Opus (picked by orch): {modelpick.why(t)}" in run("ticket", "show", t["id"])[1]
    assert modelpick.why(tickets.set_model(proj, t["id"], "sonnet", "human:severin")) is None


def test_orchs_own_routine_ticket_starts_on_sonnet_despite_its_long_note():
    long = "Look at each ticket and write one point per part. " * 30
    many = _steps(modelpick.PARTS)
    t = _t("Reviewer second look", note=long, checklist=many)
    assert modelpick.pick(t)[0] == "opus"
    assert modelpick.pick({**t, "model_hint": "small"})[0] == "sonnet"


def test_pick_is_only_ever_sonnet_or_opus():
    """ORCH-257 (owner 17 Nov): orch never picks Fable or Haiku by itself; only a person chooses them."""
    titles = ("", "x", "Use Fable for this", "haiku please", "a" * 5000, "Make me three new mockups of Home",
              "Redesign the inbox", "A concept for sync", "Fable drafts", "fast haiku typo")  # fmt: skip
    for title in titles:
        assert modelpick.pick(_t(title))[0] in modelpick.PICKED == ("sonnet", "opus")


def test_an_unknown_stored_model_counts_as_none():
    assert modelpick.chosen(_t("x", model={"name": "gpt", "by": "human:t"})) is None
    assert modelpick.label(_t("x")) is None


def test_start_picks_stores_and_passes_the_model_to_claude(proj):
    t = tickets.create(proj, "Fix a typo on the Home page", "human:t")
    p = runs.plan(proj, t["id"], agent="claude", mode="live", hooks_file="h.json")
    assert p["model"] == "sonnet"
    i = p["argv"].index("--model")
    assert p["argv"][i + 1] == "sonnet"
    t = tickets.load(proj, t["id"])
    assert t["model"]["name"] == "sonnet" and t["model"]["by"] == "orch" and t["model"]["why"]
    assert modelpick.label(t) == "Sonnet (picked by orch)"
    assert sum(h["text"].startswith("Model picked: Sonnet") for h in t["history"]) == 1
    runs.plan(
        proj, t["id"], agent="claude", mode="live", hooks_file="h.json"
    )  # the same pick: no second history line
    t = tickets.load(proj, t["id"])
    assert sum(h["text"].startswith("Model picked") for h in t["history"]) == 1


def test_oneshot_puts_the_model_before_the_prompt_separator(proj):
    t = _draft(proj, "Design the new phone screen")
    argv = runs.plan(proj, t["id"], agent="claude", mode="oneshot")["argv"]
    assert argv.index("--model") < argv.index("--") and argv[argv.index("--model") + 1] == "opus"


def test_orch_picks_again_while_no_person_chose(proj):
    t = tickets.create(proj, "Fix a typo", "human:t")
    runs.plan(proj, t["id"], agent="claude", mode="live", hooks_file="h.json")
    tickets.apply_op(proj, t["id"], lambda x: x.update(kind=dict(_DRAFT)), by="agent:x")
    assert runs.plan(proj, t["id"], agent="claude", mode="live", hooks_file="h.json")["model"] == "opus"
    assert tickets.load(proj, t["id"])["model"]["name"] == "opus"


def test_a_persons_choice_stays_until_auto(proj):
    t = _draft(proj, "Design the new phone screen")
    t = tickets.set_model(proj, t["id"], "sonnet", "human:severin")
    assert modelpick.label(t) == "Sonnet (chosen by severin)"
    p = runs.plan(proj, t["id"], agent="claude", mode="live", hooks_file="h.json")
    assert p["model"] == "sonnet"
    t = tickets.set_model(proj, t["id"], "auto", "human:severin")
    assert "model" not in t
    assert runs.plan(proj, t["id"], agent="claude", mode="live", hooks_file="h.json")["model"] == "opus"


def _sonnet_ticket(proj, title="Fix a typo on the Home page"):
    t = tickets.create(proj, title, "human:t")
    assert runs.plan(proj, t["id"], agent="claude", mode="live", hooks_file="h.json")["model"] == "sonnet"
    return t["id"]


def test_the_helper_moves_a_ticket_up_with_one_history_line(proj):
    tid = _sonnet_ticket(proj)
    t, moved = tickets.move_up(proj, tid, "the plan needs a new design", "agent:claude")
    assert moved and t["model"]["name"] == "opus" and t["model"]["by"] == "orch"
    assert t["model"]["up"]["from"] == "sonnet" and t["model"]["up"]["by"] == "agent:claude"
    assert modelpick.moved_up(t) and modelpick.label(t) == "Opus (picked by orch)"
    lines = [h["text"] for h in t["history"] if h["text"].startswith(modelpick.UP_PREFIX)]
    assert lines == ["Model moved up to Opus: the plan needs a new design"]
    # it stays on Opus at the next start although the ticket alone would pick Sonnet
    assert runs.plan(proj, tid, agent="claude", mode="live", hooks_file="h.json")["model"] == "opus"
    t, moved = tickets.move_up(proj, tid, "again", "agent:claude")  # already on Opus: nothing written
    assert not moved and sum(h["text"].startswith(modelpick.UP_PREFIX) for h in t["history"]) == 1


def test_moving_up_needs_a_reason_and_never_changes_a_persons_choice(proj):
    tid = _sonnet_ticket(proj)
    with pytest.raises(Refused, match="Say why"):
        tickets.move_up(proj, tid, " ", "agent:claude")
    tickets.set_model(proj, tid, "sonnet", "human:severin")
    with pytest.raises(Refused, match="A person chose Sonnet"):
        tickets.move_up(proj, tid, "it is hard", "agent:claude")
    assert tickets.load(proj, tid)["model"] == {"name": "sonnet", "by": "human:severin"}


def test_a_ticket_on_opus_never_moves_down_by_itself_once_a_helper_ran(proj):
    t = _draft(proj, "Design the new phone screen")
    assert runs.plan(proj, t["id"], agent="claude", mode="live", hooks_file="h.json")["model"] == "opus"
    tickets.record_session(proj, t["id"], "claude", "11111111-1111-4111-8111-111111111111", runs.host())
    tickets.apply_op(proj, t["id"], lambda x: x.update(kind={"name": "bug"}), by="agent:x")
    assert runs.plan(proj, t["id"], agent="claude", mode="live", hooks_file="h.json")["model"] == "opus"


def test_two_failed_checks_on_one_step_move_the_ticket_up(proj):
    tid = _sonnet_ticket(proj)
    c = tickets.check_add(proj, tid, "Fix the export", "agent:claude")
    cid = c[1]["id"] if isinstance(c, tuple) else c["checklist"][-1]["id"]
    tickets.check_record(proj, tid, cid, "uv run pytest -q", 1, None, "agent:claude")
    assert tickets.load(proj, tid)["model"]["name"] == "sonnet"  # one failure: stays
    tickets.check_record(proj, tid, cid, "uv run pytest -q", 0, None, "agent:claude")
    tickets.check_record(proj, tid, cid, "uv run pytest -q", 1, None, "agent:claude")
    assert tickets.load(proj, tid)["model"]["name"] == "sonnet"  # a pass in between: not twice in a row
    tickets.check_record(proj, tid, cid, "uv run pytest -q", 2, None, "agent:claude")
    t = tickets.load(proj, tid)
    assert t["model"]["name"] == "opus" and t["model"]["up"]["by"] == "orch"
    assert any(
        h["text"] == 'Model moved up to Opus: two checks failed on the step "Fix the export"'
        for h in t["history"]
    )


def test_two_failed_checks_leave_a_persons_choice(proj):
    tid = _sonnet_ticket(proj)
    tickets.set_model(proj, tid, "sonnet", "human:severin")
    c = tickets.check_add(proj, tid, "Fix the export", "agent:claude")
    cid = c[1]["id"] if isinstance(c, tuple) else c["checklist"][-1]["id"]
    for _ in range(3):
        tickets.check_record(proj, tid, cid, "make test", 1, None, "agent:claude")
    assert tickets.load(proj, tid)["model"] == {"name": "sonnet", "by": "human:severin"}


def test_cli_model_up(proj, run):
    tid = _sonnet_ticket(proj)
    code, out = run("ticket", "model", tid, "up", "--why", "it touches the sync design")[:2]
    assert code == 0 and "Moved up to Opus" in out and "next start runs on Opus" in out
    code, out = run("ticket", "model", tid, "up", "--why", "again")[:2]
    assert code == 0 and "already runs on Opus" in out
    code, out, err = run("ticket", "model", tid, "opus", "--why", "x", "--by", "human:t")[:3]
    assert code == 2 and "--why goes with up only" in out + err


def test_a_live_session_switches_model_at_its_next_turn_end(proj, monkeypatch):
    from orch import runs_live

    tid = _sonnet_ticket(proj)
    rec = runs.claim(proj, tid, "human:t", "claude", "live", pid=os.getpid())
    rec["live"] = {"state": "working", "since": tickets.now()}
    rec["up"] = True
    runs._write(proj, rec)
    sent = []

    def fake(root, *a, **k):
        if a[0] == "send-keys":
            sent.append(a[-1])
        if a[0] == "display-message":
            return subprocess.CompletedProcess(a, 0, "0 49 2\n", "")
        return subprocess.CompletedProcess(a, 0, "", "")

    monkeypatch.setattr(runs_live, "session_exists", lambda root, t: True)
    monkeypatch.setattr(runs_live, "tmux", fake)
    monkeypatch.setattr(runs_live, "PASTE_DELAY", 0)
    monkeypatch.setattr(runs_live, "MODEL_SWITCH_DELAY", 0)
    monkeypatch.setattr(runs_live, "_hold_reason", lambda *a, **k: None)
    monkeypatch.setattr(runs_live, "CALM_SECONDS", 0)
    monkeypatch.setattr(runs_live, "_pick_in_list", lambda root, t, pick, label: sent.append(label) or True)
    t, moved = tickets.move_up(proj, tid, "the plan needs a new design", "agent:claude")
    assert moved and runs_live.switch_model(proj, tid, "opus", "agent:claude")
    assert sent == []  # mid-turn: nothing is typed yet
    (item,) = runs.undelivered(proj, tid)
    assert item["text"] == "Model moved up to Opus. Go on with the ticket." and item["by"] == "agent:claude"
    rec = runs.read(proj, tid)
    rec["live"] = {"state": "idle", "since": tickets.now()}
    runs._write(proj, rec)
    assert (
        sum(runs_live.deliver(proj, tid, watcher=True) for _ in range(2)) == 0
    )  # the change alone, the notice on a later look
    assert sent == ["/model", "Enter", "Opus"]
    assert sum(runs_live.deliver(proj, tid, watcher=True) for _ in range(2)) == 1
    assert sent[3:] == [runs_live.notice_line(tid, False), "Enter"]
    rec = runs.read(proj, tid)
    assert rec["model"] == "opus" and "model_switch" not in rec
    sent.clear()
    rec["live"] = {"state": "idle", "since": tickets.now()}
    rec.pop("submit", None)
    runs._write(proj, rec)
    runs_live.deliver(proj, tid, watcher=True)
    assert "/model" not in sent  # switched once


def test_no_live_session_means_the_next_start_switches(proj):
    from orch import runs_live

    tid = _sonnet_ticket(proj)
    assert runs_live.switch_model(proj, tid, "opus", "orch") is False
    assert runs_live.switch_model(proj, tid, "fable", "orch") is False


def test_only_a_person_sets_the_model_and_only_a_known_one(proj):
    t = tickets.create(proj, "x", "human:t")
    with pytest.raises(Refused, match="Only a person"):
        tickets.set_model(proj, t["id"], "fable", "agent:claude")
    with pytest.raises(Refused, match="haiku, sonnet, opus, fable or auto"):
        tickets.set_model(proj, t["id"], "gpt", "human:t")
    assert tickets.set_model(proj, t["id"], "fable", "human:t")["model"] == {"name": "fable", "by": "human:t"}
    with pytest.raises(Refused):
        tickets.edit(proj, t["id"], None, "human:t", fields={"model": "opus"})


def test_codex_gets_no_model_and_no_pick(proj):
    t = tickets.create(proj, "Fix a typo", "human:t")
    p = runs.plan(proj, t["id"], agent="codex", mode="oneshot")
    assert p["model"] is None and "--model" not in p["argv"]
    assert "model" not in tickets.load(proj, t["id"])


def test_render_without_a_model_is_unchanged(proj):
    v = {"prompt": "Do it", "new_session": "11111111-1111-4111-8111-111111111111"}
    assert "--model" not in adapters.render("claude", "fresh", "oneshot", v, proj)


def test_cli_model_and_show(proj, run):
    t = tickets.create(proj, "Design the new phone screen", "human:t")
    code, out = run("ticket", "model", t["id"], "opus", "--json", "--by", "human:severin")[:2]
    assert code == 0 and json.loads(out)["model"] == {"name": "opus", "by": "human:severin"}
    code, out = run("ticket", "show", t["id"])[:2]
    assert "Model: Opus (chosen by severin)" in out
    code, out = run("ticket", "model", t["id"], "auto")[:2]
    assert code == 0 and "picks the model again" in out


def test_a_helper_moves_up_only_its_own_ticket(proj, run, monkeypatch):
    mine, other = _sonnet_ticket(proj), _sonnet_ticket(proj, "Fix a typo in the footer")
    monkeypatch.setenv("ORCH_RUN", "r_abcdefgh")
    monkeypatch.setenv("ORCH_TICKET", mine)
    code, out, err = run("ticket", "model", other, "up", "--why", "hard")[:3]
    assert code == 2 and "only its own ticket" in out + err
    assert tickets.load(proj, other)["model"]["name"] == "sonnet"
    code, out = run("ticket", "model", mine, "up", "--why", "the plan needs a new design")[:2]
    assert code == 0 and tickets.load(proj, mine)["model"]["name"] == "opus"


# ORCH-257: Fable as a ticket model, and the drafts way of working.


def test_cli_fable_and_show(proj, run):
    t = tickets.create(proj, "Fix the footer", "human:t")
    code, out = run("ticket", "model", t["id"], "fable", "--by", "human:severin")[:2]
    assert code == 0 and "Model: Fable (chosen by severin). It applies from the next start." in out
    assert "Model: Fable (chosen by severin)" in run("ticket", "show", t["id"])[1]
    p = runs.plan(proj, t["id"], agent="claude", mode="oneshot")
    assert p["argv"][p["argv"].index("--model") + 1] == "fable"


def test_orch_never_picks_fable_and_up_never_changes_a_persons_fable(proj, run):
    t = _draft(proj, "Make a new mockup of the inbox")
    assert tickets.pick_model(proj, t["id"], "orch") == "opus"
    tickets.set_model(proj, t["id"], "fable", "human:t")
    assert tickets.pick_model(proj, t["id"], "orch") == "fable"  # a person's choice stays
    t2, moved = tickets.move_up(proj, t["id"], "the plan needs a new design", "agent:claude")
    assert not moved and t2["model"]["name"] == "fable"
    code, out = run("ticket", "model", t["id"], "up", "--why", "hard work")[:2]
    assert code == 0 and "already runs on Fable" in out


def test_a_persons_haiku_runs_and_a_helper_asks_before_moving_up(proj, run):
    t = tickets.create(proj, "Sort the list", "human:t")
    code, out = run("ticket", "model", t["id"], "haiku", "--by", "human:severin")[:2]
    assert code == 0 and "Model: Haiku (chosen by severin)" in out
    p = runs.plan(proj, t["id"], agent="claude", mode="oneshot")
    assert p["argv"][p["argv"].index("--model") + 1] == "haiku"
    with pytest.raises(Refused, match="A person chose Haiku"):
        tickets.move_up(proj, t["id"], "the plan needs a new design", "agent:claude")
    with pytest.raises(Refused, match="Only a person"):
        tickets.set_model(proj, t["id"], "haiku", "agent:claude")


def test_a_fable_ticket_starts_the_drafts_way(proj):
    t = tickets.create(proj, "Make me a new mockup of focus mode", "human:t")
    tickets.set_model(proj, t["id"], "fable", "human:severin")
    text = runs.plan(proj, t["id"], agent="claude", mode="oneshot")["argv"][-1]
    assert "runs on Fable" in text and f"at least {runs.DRAFTS_MIN} clearly different drafts" in text
    assert "realistic data" in text and "on Opus" in text and "side by side" in text
    assert f'orch ask {t["id"]} "<question>" --choose' in text and "artifacts/<draft-c>.html" in text
    other = tickets.create(proj, "Fix a typo on the Home page", "human:t")
    assert "runs on Fable" not in runs.plan(proj, other["id"], agent="claude", mode="oneshot")["argv"][-1]


def test_a_persons_fable_switches_a_live_session_with_the_drafts_way(proj, run, monkeypatch):
    from orch import runs_live

    tid = _sonnet_ticket(proj)
    rec = runs.claim(proj, tid, "human:t", "claude", "live", pid=os.getpid())
    rec["live"] = {"state": "working", "since": tickets.now()}
    runs._write(proj, rec)
    monkeypatch.setattr(runs_live, "session_exists", lambda root, t: True)
    monkeypatch.setattr(runs_live, "tmux", lambda root, *a, **k: subprocess.CompletedProcess(a, 0, "", ""))
    monkeypatch.setattr(runs_live, "_hold_reason", lambda *a, **k: None)
    code, out = run("ticket", "model", tid, "fable", "--by", "human:severin")[:2]
    assert code == 0 and "The running helper switches when its turn ends." in out
    assert runs.read(proj, tid)["model_switch"]["to"] == "fable"
    (item,) = runs.undelivered(proj, tid)
    assert item["text"].startswith("Model set to Fable. Go on with the ticket. This ticket runs on Fable")
    assert runs_live._model_line(runs.read(proj, tid), proj) == "/model"


def test_usage_counts_fable_as_its_own_family():
    from orch import usage

    assert usage.family("claude-fable-5-2") == "fable"


def test_a_model_given_for_the_start_wins_over_an_addons_answer_not_over_a_person(proj, monkeypatch):
    # ORCH-2950: the security review helper starts on Opus even when the Usage add-on would pick Sonnet
    from orch import runs_live

    seen = []
    monkeypatch.setattr(runs, "_ask_addons", lambda *a, **k: ("claude", "sonnet", "usage"))
    # a live start needs tmux; a runner without it (Windows CI) would fall back to a real one-step run
    monkeypatch.setattr(runs_live, "available", lambda adapter: True)
    # a started run has a name: the add-ons that asked hear that it began (ORCH-5433)
    live = lambda *a, **kw: seen.append(kw["model_hint"]) or {"run": "r1"}  # noqa: E731
    monkeypatch.setattr(runs_live, "start_live", live)
    # one ticket per start, so no start can find its ticket busy
    a, b, c = (tickets.create(proj, f"Fix a typo on the Home page {n}", "human:t") for n in (1, 2, 3))
    runs.start(proj, a["id"], "human:t", mode="live", agent="claude", model="opus")
    runs.start(proj, b["id"], "human:t", mode="live", agent="claude")
    tickets.set_model(proj, c["id"], "sonnet", "human:severin")
    runs.start(proj, c["id"], "human:t", mode="live", agent="claude", model="opus")
    assert seen == ["opus", "sonnet", "sonnet"]


def test_a_model_an_addon_narrowed_shows_on_the_ticket_and_goes_when_it_does_not(proj, monkeypatch):
    # stage 2 Usage test: the helper ran on Sonnet by a Usage rule, but the ticket showed no model
    from orch import modelpick, runs_live

    answer = {"model": "sonnet"}
    monkeypatch.setattr(runs, "_ask_addons", lambda *a, **k: ("claude", answer["model"], "usage"))
    monkeypatch.setattr(runs_live, "available", lambda adapter: True)
    monkeypatch.setattr(runs_live, "start_live", lambda *a, **kw: {"run": "r1"})
    t = _draft(proj, "Design the new export flow with several parts and security")
    runs.start(proj, t["id"], "human:t", mode="live", agent="claude")
    got = tickets.load(proj, t["id"])
    assert got["model"]["name"] == "opus" and got["model"]["by"] == "orch"  # orch's own pick is kept
    assert got["model"]["start"] == {"name": "sonnet", "by": "usage"}
    assert modelpick.started_on(got) == "sonnet"
    assert modelpick.label(got) == "Sonnet for the last start (set by Usage); Opus (picked by orch)"
    lines = [h["text"] for h in got["history"] if h["text"].startswith("This start runs on")]
    assert lines == ["This start runs on Sonnet, set by usage (the ticket's model is Opus)"]
    runs.start(proj, t["id"], "human:t", mode="live", agent="claude")  # the same answer: no second line
    assert len([h for h in tickets.load(proj, t["id"])["history"] if "This start runs on" in h["text"]]) == 1
    answer["model"] = None  # the rule is gone: the start runs on the ticket's own model again
    runs.start(proj, t["id"], "human:t", mode="live", agent="claude")
    got = tickets.load(proj, t["id"])
    assert "start" not in got["model"] and modelpick.label(got) == "Opus (picked by orch)"
