"""The Pull requests page and what the merge queue did: its own group pull request, a sent-back one, long reasons."""

from prpage_util import FakeGitHub, add_ticket, gql_pr

from orch_pull_requests import poll, store, view

PR = "https://github.com/acme/app/pull/{}"
WHY = "Checks of {} on top of develop failed (its queue group was red): fix it, push, then add it to the merge queue again."


def table(v):
    (t,) = [b for b in v["blocks"] if b["type"] == "table"]
    return t


def test_the_queues_own_group_pull_request_is_not_listed_or_counted(prws):
    add_ticket(prws, "t_aaaaa1", [{"url": PR.format(1)}])
    group = gql_pr(
        103,
        title="Merge queue: #1",
        checks=[{"__typename": "CheckRun", "name": "suites", "status": "COMPLETED", "conclusion": "FAILURE"}],
    )
    group["headRefName"] = "orch-queue/develop-1798169755-505a95"
    poll.once(prws, fetch=FakeGitHub({"acme/app": [gql_pr(1), group]}))
    v = view.build(prws, running=True, queue_alive=True)
    t = table(v)
    assert [r["cells"]["num"] for r in t["rows"]] == ["#1"] and t["meta"] == "1 open"
    assert not [b for b in v["blocks"] if b.get("title") == "Needs you"]


def _sent_back(prws, red_head, after_poll=False, whole=False):
    add_ticket(prws, "t_aaaaa1", [{"url": PR.format(3)}])
    fake = FakeGitHub({"acme/app": [gql_pr(3)]})
    poll.once(prws, fetch=fake)
    store.add(prws, PR.format(3), "t_aaaaa1", "test")
    store.set_state(prws, PR.format(3), store.OUT, WHY.format(PR.format(3)), red_head=red_head)
    if after_poll:
        poll.once(prws, fetch=fake)
    row = table(view.build(prws, running=True, queue_alive=True))["rows"][0]
    return row if whole else row["cells"]


def test_a_sent_back_pull_request_shows_the_queues_reason_before_the_next_github_read(prws):
    row = _sent_back(prws, f"{3:040x}", whole=True)
    assert row["cells"]["state"] == "Sent back" and row["tones"] == {"state": "bad"}
    assert row["cells"]["why"].startswith("Its checks were red.")


def test_a_sent_back_pull_request_keeps_the_queues_reason_after_the_next_github_read(prws):
    cells = _sent_back(prws, f"{3:040x}", after_poll=True)
    assert cells["state"] == "Sent back" and cells["why"].startswith("Its checks were red.")


def test_a_new_commit_ends_the_queues_verdict(prws):
    cells = _sent_back(prws, "f" * 40)
    assert cells["state"] == "Ready to merge"


def test_a_long_row_text_ends_at_a_whole_word(prws):
    add_ticket(prws, "t_aaaaa1", [{"url": PR.format(3)}])
    poll.once(prws, fetch=FakeGitHub({"acme/app": [gql_pr(3)]}))
    store.add(prws, PR.format(3), "t_aaaaa1", "test")
    store.set_state(prws, PR.format(3), store.WAITING, "waits again: " + "somewhere " * 40)
    why = table(view.build(prws, running=True, queue_alive=True))["rows"][0]["cells"]["why"]
    assert len(why) <= 200 and why.endswith("somewhere…")


def test_a_sent_back_pull_request_only_the_queue_knows_the_ticket_of_names_it(prws):
    add_ticket(prws, "t_aaaaa1")
    fake = FakeGitHub({"acme/app": [gql_pr(3)]})
    poll.read(prws, {"acme/app": []}, data := poll.load(prws), fetch=fake)
    poll.save(prws, data)
    store.add(prws, PR.format(3), "t_aaaaa1", "test")
    store.set_state(prws, PR.format(3), store.OUT, WHY.format(PR.format(3)), red_head=f"{3:040x}")
    cells = table(view.build(prws, running=True, queue_alive=True))["rows"][0]["cells"]
    assert cells["ticket"] == "DM-1" and "make a ticket" not in cells["why"]


def _back(prws, why, monkeypatch, runs, **extra):
    """A pull request GitHub calls ready, that the queue sent back with `why`; `runs`: what `orch run list` says."""
    add_ticket(prws, "t_aaaaa1", [{"url": PR.format(3)}])
    poll.once(prws, fetch=FakeGitHub({"acme/app": [gql_pr(3)]}))
    store.add(prws, PR.format(3), "t_aaaaa1", "test", base="develop")
    store.set_state(prws, PR.format(3), store.OUT, why, **extra)
    monkeypatch.setattr(view, "_runs", lambda root: runs)
    return table(view.build(prws, running=True, queue_alive=True))["rows"][0]["cells"]


def test_a_sent_back_one_names_the_red_checks_and_says_repair_it(prws, monkeypatch):
    why = f"Checks of {PR.format(3)} failed again after one rerun: lint, light; first failing test: x. Fix it, push"
    cells = _back(prws, why, monkeypatch, {}, red_head=f"{3:040x}")
    assert cells["state"] == "Sent back" and cells["why"] == "Its checks were red: lint, light. Repair it."


def test_one_sent_back_for_a_conflict_does_not_read_ready_to_merge(prws, monkeypatch):
    why = f"{PR.format(3)} conflicts with develop: merge develop into the branch by hand, push, add it again."
    cells = _back(prws, why, monkeypatch, {}, back_head=f"{3:040x}", back_for="conflict")
    assert cells["state"] == "Sent back" and cells["why"] == "It has a conflict with develop. Repair it."


def test_a_sent_back_one_a_helper_is_on_does_not_ask_you_to_repair_it(prws, monkeypatch):
    cells = _back(prws, WHY.format(PR.format(3)), monkeypatch, {"t_aaaaa1": "h"}, red_head=f"{3:040x}")
    assert cells["why"].startswith("Its checks were red. A helper is running on DM-1")


def test_one_a_person_took_out_is_not_sent_back(prws):
    add_ticket(prws, "t_aaaaa1", [{"url": PR.format(3)}])
    poll.once(prws, fetch=FakeGitHub({"acme/app": [gql_pr(3)]}))
    store.add(prws, PR.format(3), "t_aaaaa1", "test")
    store.remove(prws, PR.format(3), "human:owner")
    assert (
        table(view.build(prws, running=True, queue_alive=True))["rows"][0]["cells"]["state"]
        == "Ready to merge"
    )
