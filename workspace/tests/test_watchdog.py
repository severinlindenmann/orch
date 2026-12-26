"""The watchdog (ORCH-4655): a failure opens ONE ticket (high, Ready) with a helper on it, and feeds it until
it is done. No real server, add-on or agent: the probes and the start are replaced."""

import json

import pytest

from orch import addons, brake, config, look, runs, runs_live, services, tickets, watchdog
from orch.errors import Refused

STEP = watchdog.MIN_GAP + 1
QUEUE = {"label": "Merge queue", "fails": "nothing works on it", "args": ["queue", "check"]}


class World:
    """What the checks see; tests change it between passes."""

    def __init__(self, root):
        self.root, self.now = root, 1_800_000_000.0
        self.up = {"relay": True, "publish": True}
        self.parts = []
        self.answer = (0, "fine")
        self.starts, self.sent = [], []
        self.start_error = None

    def fail(self, line="stopped"):
        """The add-on check fails on two passes in a row; the answer of the second."""
        self.answer = (1, line)
        self.go()
        return self.go()

    def go(self, **k):
        self.now += STEP
        return watchdog.run_pass(self.root, now=self.now, run=lambda argv, root: self.answer, **k)


@pytest.fixture
def w(proj, run, monkeypatch):
    assert run("init", "--by", "human:pat")[0] == 0
    x = World(proj)
    config.set_watchdog(proj, True)
    monkeypatch.setattr(addons, "active", lambda root: {"relay": {}, "publish": {}, "beta": {}})
    monkeypatch.setattr(addons, "active_manifests", lambda root: {"beta": {"watch": [QUEUE]}})
    monkeypatch.setattr(look, "connected", lambda root: ["relay"])
    monkeypatch.setattr(watchdog, "server_ok", lambda root, name: x.up[name])
    monkeypatch.setattr(services, "workspace_rows", lambda root: x.parts)

    def start(root, tid, by, **k):
        if x.start_error:
            raise Refused(x.start_error)
        x.starts.append((tid, by, k))
        return {}

    monkeypatch.setattr(runs, "start", start)
    monkeypatch.setattr(runs_live, "send", lambda root, tid, by, text, **k: x.sent.append((tid, text)))
    return x


def history(w, tid):
    return "\n".join(h["text"] for h in tickets.load(w.root, tid)["history"])


def test_a_failure_opens_one_high_ready_ticket_and_starts_a_helper(w):
    assert w.go()["problems"] == [] and tickets.list_all(w.root) == []
    w.answer = (1, "2 pull requests wait\nand more")
    assert w.go()["problems"] == [] and tickets.list_all(w.root) == []  # once can be a restart
    res = w.go()
    assert res["opened"] and res["started"]
    t = tickets.load(w.root, res["ticket"])
    assert t["status"] == "ready" and tickets.priority(t) == "high"
    assert t["title"] == "Watchdog: Merge queue: nothing works on it (2 pull requests wait)"
    assert w.starts == [(t["id"], watchdog.BY, {"priority": "high", "over_limit": True})]
    # still there on the next passes: no second ticket, no second line, no second helper
    before = len(t["history"])
    for _ in range(3):
        again = w.go()
        assert again["new"] == [] and not again["opened"] and again["ticket"] == t["id"]
    assert len(tickets.list_all(w.root)) == 1 and len(w.starts) == 1 and w.sent == []
    assert len(tickets.load(w.root, t["id"])["history"]) == before


def test_a_server_counts_only_when_down_on_two_passes_in_a_row(w):
    w.up["relay"] = False
    assert w.go()["problems"] == []
    w.up["relay"] = True
    assert w.go()["problems"] == []
    w.up["relay"] = False
    assert w.go()["problems"] == []
    assert w.go()["problems"] == ["The relay does not answer"]


def test_a_server_that_is_not_connected_is_never_asked_or_named(w):
    w.up["publish"] = False
    w.go()
    assert w.go()["problems"] == []


def test_two_quick_passes_are_not_two_in_a_row(w):
    w.up["relay"] = False
    w.go()
    assert watchdog.run_pass(w.root, now=w.now + 5) == {"skipped": "just ran"}
    assert tickets.list_all(w.root) == []


def test_an_early_crash_report_is_no_second_look(w):
    w.up["relay"] = False
    w.go()
    res = watchdog.run_pass(w.root, now=w.now + 5, crashed=["wakes: boom"])
    assert res["problems"] == ["A part of orch crashed: wakes: boom"] and res["opened"]
    assert w.go()["new"] == ["The relay does not answer"]  # the real second look


def test_checks_over_the_time_budget_are_not_known(w, monkeypatch):
    tid = w.fail()["ticket"]
    monkeypatch.setattr(watchdog, "CHECKS_BUDGET", -1)
    w.answer = (0, "fine")
    assert w.go()["gone"] == [] and w.go()["ticket"] == tid


def test_a_background_part_down_twice_counts_and_one_turned_off_never(w):
    w.parts = [{"addon": "beta", "running": False}, {"addon": "gamma", "running": False, "idle": True}]
    assert w.go()["problems"] == []
    assert w.go()["problems"] == ["The background part of beta is not running (start it with: orch start)"]


def test_a_new_problem_goes_on_the_open_ticket_and_to_its_helper(w):
    tid = w.fail()["ticket"]
    w.go(crashed=["wakes: ValueError: boom"])
    assert len(tickets.list_all(w.root)) == 1
    assert "A part of orch crashed: wakes: ValueError: boom" in history(w, tid)
    assert w.sent[0][0] == tid and "boom" in w.sent[0][1]
    w.answer = (0, "fine")
    assert w.go()["gone"] == ["Merge queue: nothing works on it (stopped)"]
    assert "no longer sees: Merge queue" in history(w, tid)


def test_a_problem_the_ticket_refused_is_added_on_the_next_pass(w, monkeypatch):
    tid = w.fail()["ticket"]
    real = tickets.log

    def busy(*a, **k):
        raise Refused("The ticket is locked.")

    w.up["relay"] = False
    w.go()
    monkeypatch.setattr(tickets, "log", busy)
    with pytest.raises(Refused):
        w.go()
    monkeypatch.setattr(tickets, "log", real)
    assert w.go()["new"] == ["The relay does not answer"]
    assert "The relay does not answer" in history(w, tid)


def test_a_new_problem_brings_a_ticket_in_review_back_to_work(w):
    tid = w.fail()["ticket"]
    tickets.set_status(w.root, tid, "review", "human:pat", person=True)
    w.go()  # the same problem: Review stays
    assert tickets.load(w.root, tid)["status"] == "review" and len(w.starts) == 1
    w.go(crashed=["wakes: boom"])
    assert tickets.load(w.root, tid)["status"] == "ready"
    assert [s[0] for s in w.starts] == [tid, tid]


def test_after_done_a_new_problem_gets_a_new_ticket_and_an_old_one_only_after_a_day(w):
    first = w.fail()["ticket"]
    tickets.set_status(w.root, first, "done", "human:pat", person=True)
    assert not w.go()["opened"]  # the cause may take a while to go away
    second = w.go(crashed=["wakes: boom"])
    assert second["opened"] and second["ticket"] != first
    tickets.set_status(w.root, second["ticket"], "done", "human:pat", person=True)
    w.now += watchdog.AGAIN_AFTER
    third = w.go()
    assert third["opened"] and third["new"] == ["Merge queue: nothing works on it (stopped)"]


def test_a_problem_that_went_away_and_came_back_counts_again(w):
    tickets.set_status(w.root, w.fail()["ticket"], "done", "human:pat", person=True)
    w.answer = (0, "fine")
    w.go()
    assert w.fail()["opened"]


def test_wont_do_keeps_quiet_until_the_problem_went_away(w):
    tickets.set_status(w.root, w.fail()["ticket"], "dropped", "human:pat", person=True)
    w.now += 3 * watchdog.AGAIN_AFTER
    assert not w.go()["opened"]
    w.answer = (0, "fine")
    w.go()
    assert w.fail()["opened"]


def test_a_pass_cut_off_before_its_ticket_opens_it_next_time(w, monkeypatch):
    real = tickets.create

    def cut(*a, **k):
        raise KeyboardInterrupt

    monkeypatch.setattr(tickets, "create", cut)
    with pytest.raises(KeyboardInterrupt):
        w.fail()
    monkeypatch.setattr(tickets, "create", real)
    assert w.go()["opened"]
    w.go()
    assert len(tickets.list_all(w.root)) == 1


def test_not_known_changes_nothing_and_a_crashed_check_counts_twice(w):
    tid = w.fail()["ticket"]
    w.answer = (3, "GitHub did not answer")
    res = w.go()
    assert res["gone"] == [] and res["new"] == []
    w.answer = (1, "")  # a Python crash ends with 1 and prints nothing
    assert w.go()["new"] == []
    res = w.go()
    assert res["gone"] == [] and res["ticket"] == tid
    assert res["new"] == ["Merge queue: the check itself crashed (orch beta queue check, exit 1)"]


def test_a_look_that_crashes_is_a_problem_and_hides_no_other(w, monkeypatch):
    def boom(root):
        raise ValueError("no list")

    monkeypatch.setattr(services, "workspace_rows", boom)
    got = w.fail()["problems"]
    assert "A part of orch crashed: watchdog background parts: ValueError: no list" in got
    assert "Merge queue: nothing works on it (stopped)" in got
    assert len(tickets.list_all(w.root)) == 1


def test_a_failed_start_is_tried_again_until_it_goes(w):
    w.start_error = "No agent here."
    res = w.fail()
    assert res["opened"] and not res["started"] and res["why"] == "No agent here."
    w.start_error = None
    assert w.go()["started"] and len(w.starts) == 1
    w.go()
    assert len(w.starts) == 1


def test_a_ticket_that_waits_for_the_person_gets_no_second_helper(w):
    tid = w.fail()["ticket"]
    tickets.set_status(w.root, tid, "waiting", "human:pat", person=True)
    w.go(crashed=["wakes: boom"])
    assert tickets.load(w.root, tid)["status"] == "waiting" and len(w.starts) == 1 and len(w.sent) == 1


def test_a_secret_in_a_checks_line_is_written_nowhere(w):
    res = w.fail("token " + "ghp_" + "a1B2" * 9)
    assert res["new"] == ["Merge queue: nothing works on it"]
    assert "ghp_" not in json.dumps(tickets.load(w.root, res["ticket"]))
    assert "ghp_" not in watchdog._path(w.root).read_text()


def test_off_paused_and_dry_run_change_nothing(w, run):
    w.answer = (1, "stopped")
    w.go()
    res = w.go(dry_run=True)
    assert res["new"] and res["ticket"] is None and tickets.list_all(w.root) == []
    brake.pause(w.root, "human:pat")
    assert w.go() == {"skipped": "paused"}
    brake.resume(w.root)
    config.set_watchdog(w.root, False)
    assert w.go() == {"skipped": "off"} and tickets.list_all(w.root) == []
    assert "orch config set workflow.watchdog on" in run("doctor", "watchdog")[1]


def test_only_a_person_turns_it_on(proj, run):
    assert json.loads(run("config", "get", "workflow.watchdog", "--json")[1]) == {"workflow.watchdog": False}
    code, _, err = run("config", "set", "workflow.watchdog", "on", "--by", "agent:x")
    assert code == 2 and "--run" in err
    assert run("config", "set", "workflow.watchdog", "maybe", "--by", "human:pat")[0] == 2
    assert run("config", "set", "workflow.watchdog", "on", "--by", "human:pat")[0] == 0
    assert watchdog.enabled(proj)
    assert run("config", "set", "workflow.watchdog", "off", "--by", "agent:x")[0] == 0


def test_the_command_says_what_it_did(w, run, monkeypatch):
    monkeypatch.setattr(watchdog, "_run_orch", lambda argv, root: (0, "fine"))
    code, out, err = run("doctor", "watchdog", "--crashed", "wakes: boom")
    assert code == 0, err
    assert "1 problem(s):" in out and "Opened ticket" in out
    assert json.loads(run("doctor", "watchdog", "--json")[1]) == {"skipped": "just ran"}


def test_the_manifest_table_is_checked():
    m = {"watch": [dict(QUEUE)]}
    addons._check_selfcheck(m, "watch")
    for bad in ([dict(QUEUE)] * 4, [{"label": "x"}], [{**QUEUE, "args": ["; rm"]}], "x"):
        with pytest.raises(Refused, match="watch"):
            addons._check_selfcheck({"watch": bad}, "watch")


def test_doctor_says_when_nothing_runs_it(w):
    assert watchdog.doctor_row(w.root)["ok"] is False
    w.go()
    assert watchdog.doctor_row(w.root, w.now + 60)["ok"] is True
    late = watchdog.doctor_row(w.root, w.now + 2 * 3600)
    assert late["ok"] is False and "orch start" in late["next"]
    config.set_watchdog(w.root, False)
    assert watchdog.doctor_row(w.root) is None
