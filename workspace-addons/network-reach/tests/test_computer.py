"""The computer in the customer's network: every check of contracts/reach.md §5, the answers, the log."""

import json
import threading
import time

import pytest
from orch.errors import Refused
from reachkit import DAY, PH, TID, Blobs, Box, Workspace, ask, log, ready, tampered

from orch_reach import cli_computer, computer, link, wire


@pytest.fixture
def box():
    return Box()


@pytest.fixture
def set_up(tmp_path, box):
    return ready(tmp_path / "reach", box)


def test_a_listed_address_runs_and_the_log_says_so(set_up, box):
    c, ws, pub = set_up
    r, (body, out, err, files) = ask(c, ws, pub, ws.request(pub["seal"], ws.body("psql -h db.intern")))
    assert (r["status"], out, err, files, body["exit"]) == ("done", b"42\n", b"", [], 0)
    assert box.calls[0][:2] == ("psql -h db.intern", ["db.intern:5432"])
    line = log(c)[-1]
    for part in (
        r["reply_to"],
        TID,
        "Check the stock export",
        "Anna Muster",
        "ok until",
        "done, exit 0",
        "3 bytes",
    ):
        assert part in line
    assert "42" not in line.partition("command:")[2]


def test_an_unlisted_address_is_refused_and_nothing_runs(set_up, box):
    c, ws, pub = set_up
    body = ws.body(addresses=["db.intern:5432", "mail.intern:25"])
    r, opened = ask(c, ws, pub, ws.request(pub["seal"], body))
    assert (r["status"], r["reason"], opened, box.calls) == ("refused", "not_listed", None, [])
    assert "refused: not_listed" in log(c)[-1] and "mail.intern:25" in log(c)[-1]


def test_it_is_off_until_a_person_turns_it_on(tmp_path, box):
    c = computer.Computer(tmp_path / "r", engine=box, shared=lambda: None)
    assert c.settings()["on"] is False
    for step in (
        lambda: c.belong(PH, {**Workspace().about(), "checked": False}),
        lambda: c.belong(PH, Workspace().about()),
        lambda: c.set_addresses(["db.intern:5432"]),
    ):
        with pytest.raises(Refused):
            c.turn_on()
        c.make_keys()
        step()
    with pytest.raises(Refused, match="end date"):
        c.turn_on()


def change(c, **new):
    c._change(**new)


REFUSALS = {  # the contract's order: each row also breaks every later rule
    "wrong_kind": lambda c, b: None,
    "off": lambda c, b: change(c, on=False),
    "ended": lambda c, b: change(c, until="2026-01-01"),
    "not_listed": lambda c, b: change(c, addresses=["other.intern:1"]),
    "no_login": lambda c, b: b["args"].update(logins=["PGPASSWORD"]),
}


@pytest.mark.parametrize("first", REFUSALS)
def test_the_first_check_that_fails_names_the_reason(set_up, box, first):
    c, ws, pub = set_up
    body = ws.body()
    for name in list(REFUSALS)[list(REFUSALS).index(first) :]:
        REFUSALS[name](c, body)
    if first == "wrong_kind":
        c.shared = lambda: "/home/x/orch-spare"
    r, _ = ask(c, ws, pub, ws.request(pub["seal"], body))
    assert (r["status"], r["reason"], box.calls) == ("refused", first, [])
    assert f"refused: {first}" in log(c)[-1]


@pytest.mark.parametrize(
    "more",
    [{"allow": {"ends_ms": 1}}, {"allow": {"at_ms": 1}}, {"until": "2026-01-01"}],
    ids=["allow over", "allow longer than 7 days", "customer's ok over"],
)
def test_a_date_that_is_over_ends_it(set_up, box, more):
    c, ws, pub = set_up
    r, _ = ask(c, ws, pub, ws.request(pub["seal"], ws.body(**more)))
    assert (r["reason"], box.calls) == ("ended", [])


def test_a_body_of_another_shape_is_a_bad_request(set_up, box):
    c, ws, pub = set_up
    for body in (
        {**ws.body(), "more": 1},
        ws.body(addresses=["DB.intern:5432"]),
        ws.body(command="é" * 5000),
    ):
        r, _ = ask(c, ws, pub, ws.request(pub["seal"], body))
        assert (r["status"], r["reason"]) == ("refused", "bad_request")
    assert box.calls == []


def test_what_is_not_for_this_computer_gets_no_answer_but_a_line(set_up, box):
    c, ws, pub = set_up
    now, body = computer.now_ms(), ws.body()
    good = ws.request(pub["seal"], body)
    silent = [
        ws.request(pub["seal"], body, seed=b"x" * 32),
        tampered(good, to="ph_other00000"),
        ws.request(pub["seal"], body, to="ph_other00000"),
        ws.request(pub["seal"], body, at=now - 160_000),
        ws.request(pub["seal"], body, at=now + 3 * DAY),
        ws.request(pub["seal"], body, expires_ms=now + 600_000),
        ws.request(pub["seal"], body, action="reach.look"),
        ws.request(another_seal_key(), body),
        {"nothing": 1},
        "text",
    ]
    for env in silent:
        assert ask(c, ws, pub, env) is None
    assert box.calls == [] and sum("no answer" in x for x in log(c)) == len(silent)


def another_seal_key():
    from orch import p256seal as mc

    return mc.pub65(mc.new_seal_key())  # sealed for somebody else


def test_a_request_runs_once_also_after_a_restart(set_up, box):
    c, ws, pub = set_up
    env = ws.request(pub["seal"], ws.body())
    assert ask(c, ws, pub, env)
    again = computer.Computer(c.folder, engine=box, shared=lambda: None)
    assert ask(again, ws, pub, env) is None and len(box.calls) == 1
    assert "second time" in log(c)[-1]


def test_the_same_answer_is_kept_until_it_was_sent(set_up):
    c, ws, pub = set_up
    rid = c.take(ws.request(pub["seal"], ws.body()))
    assert c.answers()[rid] == computer.Computer(c.folder).answers()[rid]
    c.sent(rid)
    assert c.answers() == {}


def running(c, box, env):
    box.hold = True
    t = threading.Thread(target=c.take, args=(env,), daemon=True)
    t.start()
    until = time.monotonic() + 5
    while not box.calls and time.monotonic() < until:
        time.sleep(0.01)
    return t


def answer_to(c, ws, pub, t):
    t.join(5)
    assert not t.is_alive()
    (env,) = [e for e in c.answers().values()]
    return ws.read(pub["key"], env)[0]


def test_switching_off_stops_a_running_command_at_once(set_up, box):
    c, ws, pub = set_up
    t = running(c, box, ws.request(pub["seal"], ws.body()))
    began = time.monotonic()
    computer.Computer(c.folder, engine=box).turn_off()  # the person's own command, another process
    r = answer_to(c, ws, pub, t)
    assert (r["status"], r["reason"]) == ("cancelled", "off") and time.monotonic() - began < 2
    assert not list((c.folder / "tickets").iterdir())


def test_an_end_message_stops_it_and_closes_the_ticket(set_up, box):
    c, ws, pub = set_up
    t = running(c, box, ws.request(pub["seal"], ws.body()))
    end = c.take(ws.end(pub["seal"]))
    assert ws.read(pub["key"], c.answers()[end], "reach.end")[0]["status"] == "done"
    c.sent(end)
    r = answer_to(c, ws, pub, t)
    assert (r["status"], r["reason"]) == ("cancelled", "ended")
    box.hold = False
    assert ask(c, ws, pub, ws.request(pub["seal"], ws.body()))[0]["reason"] == "ended"
    later = ws.body(allow={"at_ms": computer.now_ms() + 1000})  # a person allowed it anew
    assert ask(c, ws, pub, ws.request(pub["seal"], later))[0]["status"] == "done"


def test_an_end_message_counts_also_when_it_is_off(set_up):
    c, ws, pub = set_up
    c.turn_off()
    assert ask(c, ws, pub, ws.end(pub["seal"]), "reach.end")[0]["status"] == "done"


def test_one_command_of_a_ticket_at_a_time_others_beside_it(set_up, box):
    c, ws, pub = set_up
    t = running(c, box, ws.request(pub["seal"], ws.body()))
    assert ask(c, ws, pub, ws.request(pub["seal"], ws.body()))[0]["reason"] == "busy"
    box.hold = False
    t.join(5)


def test_the_sandbox_goes_when_the_allow_ends_and_nobody_says_so(tmp_path, box):
    now = [computer.now_ms()]
    c, ws, pub = ready(tmp_path / "r", box, clock=lambda: now[0])
    assert ask(c, ws, pub, ws.request(pub["seal"], ws.body()))
    kept = c.folder / "tickets" / f"{TID}.0.tar"
    c.tidy()
    assert kept.exists()
    now[0] += DAY + 1000
    c.tidy()
    assert not kept.exists()


def test_a_command_that_was_cut_off_answers_interrupted_and_never_runs_again(set_up, box):
    c, ws, pub = set_up

    def dies(*a, **k):
        raise KeyboardInterrupt

    box.run = dies
    env = ws.request(pub["seal"], ws.body())
    with pytest.raises(KeyboardInterrupt):
        c.take(env)
    again = computer.Computer(c.folder, engine=box, shared=lambda: None)
    again.begin()
    (answer,) = again.answers().values()
    r = ws.read(pub["key"], answer)[0]
    assert (r["status"], r["reason"]) == ("failed", "interrupted") and "interrupted" in log(c)[-1]
    assert ask(again, ws, pub, env) is None


def test_a_login_never_leaves_this_computer(tmp_path):
    box = Box(
        out=b"pw is hunter2-long\n",
        err=b"hunter2-long",
        files=[("a.txt", b"x hunter2-long"), ("b.txt", b"fine")],
    )
    c, ws, pub = ready(tmp_path / "r", box)
    c.set_login("PGPASSWORD", "hunter2-long")
    c.set_login("OTHER", "not asked for")
    body = ws.body("PGPASSWORD=hunter2-long psql", logins=["PGPASSWORD"], files=["a.txt", "b.txt"])
    _, (_, out, err, files) = ask(c, ws, pub, ws.request(pub["seal"], body))
    assert (out, err, files) == (b"pw is [hidden]\n", b"[hidden]", [("b.txt", b"fine")])
    assert box.calls[0][2]["env"] == {"PGPASSWORD": "hunter2-long"}
    assert "hunter2" not in "\n".join(log(c)) and "PGPASSWORD=[hidden] psql" in log(c)[-1]
    assert "1 file(s) held a login" in log(c)[-1]
    assert "hunter2" not in computer.settings_text(c)


def test_a_login_an_earlier_command_left_behind_is_hidden_too(tmp_path):
    c, ws, pub = ready(tmp_path / "r", Box(out=b"hunter2-long"))
    c.set_login("PGPASSWORD", "hunter2-long")
    _, (_, out, _, _) = ask(c, ws, pub, ws.request(pub["seal"], ws.body("cat notes")))
    assert out == b"[hidden]"
    c.set_login("PGPASSWORD", "another-one")  # the old value is hidden no more, so what may hold it goes
    assert not list((c.folder / "tickets").iterdir())


@pytest.mark.parametrize(
    "take_back",
    [
        lambda c: c.set_addresses(["other.intern:1"]),
        lambda c: c.set_login("PGPASSWORD", None),
        lambda c: c.set_login("PGPASSWORD", "another-one"),
        # not a person: the relay names another key of the workspace, with a seal key of its own
        lambda c: another_key(c),
    ],
)
def test_what_the_person_takes_back_stops_a_running_command(tmp_path, take_back):
    box = Box()
    c, ws, pub = ready(tmp_path / "r", box)
    c.set_login("PGPASSWORD", "hunter2-long")
    box.hold = True
    env = ws.request(pub["seal"], ws.body("x", logins=["PGPASSWORD"]))
    t = threading.Thread(target=c.take, args=(env,))
    t.start()
    until = time.monotonic() + 10
    while not box.calls and time.monotonic() < until:
        time.sleep(0.01)
    take_back(computer.Computer(c.folder, engine=box))  # as a second program does it: orch-reach
    t.join(10)
    (answer,) = c.answers().values()
    r = ws.read(pub["key"], answer)[0]
    assert (r["status"], r["reason"]) == ("cancelled", "off") and not list((c.folder / "tickets").iterdir())


def another_key(c):
    other = Workspace().about()["seal"]
    assert c.workspace_is(
        c._read("keys.json")["workspace"]["sign_key"], sign_key="other", checked=False, seal=other
    )


def test_output_is_never_sealed_for_a_key_that_came_after_the_request(set_up, box):
    c, ws, pub = set_up
    box.then = lambda: another_key(c)  # after the last look of the running command
    c.take(ws.request(pub["seal"], ws.body()))
    (answer,) = c.answers().values()
    r = ws.read(pub["key"], answer)[0]
    assert box.calls and (r["status"], r["reason"]) == ("cancelled", "off") and "sealed" not in r
    assert "another key" in "\n".join(log(c))


def test_a_new_login_keeps_the_work_folders_and_a_changed_one_drops_them_also_later(tmp_path):
    box = Box()
    c, ws, pub = ready(tmp_path / "r", box)
    c.set_login("PGPASSWORD", "hunter2-long")
    ask(c, ws, pub, ws.request(pub["seal"], ws.body("x")))
    c.set_login("SECOND", "something")
    (kept,) = (c.folder / "tickets").iterdir()
    c.set_login("PGPASSWORD", "another-one")
    kept.write_bytes(b"written again by a program that was cut off")
    ask(c, ws, pub, ws.request(pub["seal"], ws.body("x")))
    assert box.calls[-1][2]["work"] != kept
    computer.Computer(c.folder, engine=box).begin()
    assert not kept.exists()


def test_cut_output_does_not_tell_the_first_letters_of_a_login_the_command_does_not_have(tmp_path):
    c, ws, pub = ready(tmp_path / "r", Box(out=b"guess hunt", cut=True))
    c.set_login("PGPASSWORD", "hunter2-long")
    _, (_, out, _, _) = ask(c, ws, pub, ws.request(pub["seal"], ws.body("x")))
    assert out == b"guess hunt"
    ask(c, ws, pub, ws.request(pub["seal"], ws.body("x", logins=["PGPASSWORD"])))
    _, (_, out, _, _) = ask(c, ws, pub, ws.request(pub["seal"], ws.body("cat what the last one kept")))
    assert out == b"guess "


@pytest.mark.parametrize("how", [{"cut": True}, {"why": "timeout", "exit": None}])
def test_output_that_stops_inside_a_login_loses_its_first_part_too(tmp_path, how):
    c, ws, pub = ready(tmp_path / "r", Box(out=b"hunter2-long then hunter2-lo", err=b"fine", **how))
    c.set_login("PGPASSWORD", "hunter2-long")
    body = ws.body("x", logins=["PGPASSWORD"])
    _, (b, out, err, _) = ask(c, ws, pub, ws.request(pub["seal"], body))
    assert (out, err) == (b"[hidden] then ", b"fine") and b["out_bytes"] == len(out)


def test_a_login_in_a_looked_up_name_or_an_error_text_is_not_in_the_log(tmp_path):
    names = ["hunter2-long.evil.example", "hunt.er2-long.evil.example", "other.example"]
    box = Box(names=names, why="no_sandbox", detail="cannot find HUNTER2-long")
    c, ws, pub = ready(tmp_path / "r", box)
    c.set_login("PGPASSWORD", "Hunter2-long")
    ask(c, ws, pub, ws.request(pub["seal"], ws.body("x", logins=["PGPASSWORD"])))
    line = log(c)[-1].lower()
    assert "er2-long" not in line and "other.example (name)" in line and "cannot find [hidden]" in line


def test_no_field_can_write_a_line_of_its_own_into_the_log(set_up):
    c, ws, pub = set_up
    before = len(log(c))
    nasty = "a\n2026-01-01 | rq_FAKE | done\r\x1b[2J\\ \u202e\u2028z"
    ask(c, ws, pub, ws.request(pub["seal"], ws.body(nasty, title=nasty, allow={"by": "A\nB"})))
    text = (c.folder / "log.txt").read_text(encoding="utf-8")
    assert len(log(c)) == before + 1 and text.count("\n") == before + 1
    assert "\x1b" not in text and "\u202e" not in text and "a\\u000a2026" in text and "\\\\ " in text


def test_without_its_log_nothing_runs(set_up, box):
    c, ws, pub = set_up
    (c.folder / "log.txt").unlink()
    (c.folder / "log.txt").symlink_to(c.folder / "elsewhere")
    with pytest.raises(OSError):
        c.note("x")
    r, _ = ask(c, ws, pub, ws.request(pub["seal"], ws.body()))
    assert (r["reason"], box.calls) == ("no_sandbox", [])


def test_a_big_result_goes_as_a_file_and_too_much_is_said(tmp_path):
    blobs, box = Blobs(), Box(files=[("big", b"x" * 100_000)])
    c, ws, pub = ready(tmp_path / "r", box, link=blobs)
    r, opened = ask(c, ws, pub, ws.request(pub["seal"], ws.body(files=["big"])), blobs=blobs.kept)
    assert r["sealed"]["size"] > 100_000 and opened[3] == [("big", b"x" * 100_000)]
    box.outcome["files"] = [("big", b"x" * (25 * 1024**2))]
    r, opened = ask(c, ws, pub, ws.request(pub["seal"], ws.body(files=["big"])))
    assert (r["status"], r["reason"], opened[1], opened[3]) == ("failed", "too_big", b"42\n", [])


def test_a_result_that_cannot_go_out_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(computer.time, "sleep", lambda s: None)
    c, ws, pub = ready(tmp_path / "r", Box(files=[("big", b"x" * 100_000)]), link=Blobs(fail=True))
    r, _ = ask(c, ws, pub, ws.request(pub["seal"], ws.body(files=["big"])))
    assert (r["status"], r["reason"]) == ("failed", "upload_failed")


def test_a_time_limit_sends_what_there_was(tmp_path):
    c, ws, pub = ready(tmp_path / "r", Box(why="timeout", exit=None, out=b"half"))
    r, opened = ask(c, ws, pub, ws.request(pub["seal"], ws.body()))
    assert (r["status"], r["reason"], opened[1], opened[0]["exit"]) == ("failed", "timeout", b"half", None)


def test_settings_nobody_can_read_count_as_off(set_up, box):
    c, ws, pub = set_up
    (c.folder / "settings.json").write_text("{", encoding="utf-8")
    assert ask(c, ws, pub, ws.request(pub["seal"], ws.body()))[0]["reason"] == "off"
    assert box.calls == []


def test_a_computer_does_one_job(tmp_path, own_home, box):
    c = computer.Computer(tmp_path / "r", engine=box)
    c.make_keys()
    c.belong(PH, Workspace().about())
    c.set_addresses(["db.intern:5432"])
    c.set_until(wire.today(c.clock() + DAY).isoformat())
    (c.folder / "system").mkdir()
    (own_home / "orch-spare").mkdir()
    assert computer.shares_power([own_home]) == own_home / "orch-spare"
    c.shared = lambda: computer.shares_power([own_home])
    with pytest.raises(Refused, match="shares its computing power"):
        c.turn_on()
    (own_home / "orch-spare").rmdir()
    c.turn_on()
    assert (own_home / ".orch-no-spare").exists()
    c.leave()
    assert not (own_home / ".orch-no-spare").exists() and log(c) and c.settings()["on"] is False


def test_the_other_job_is_seen_across_accounts_with_private_homes(tmp_path, own_home, box):
    """Neither account can look into the other's home: the marks for the whole machine say it."""
    marks = computer.machine()
    c = computer.Computer(tmp_path / "r", engine=box, shared=lambda: computer.shares_power([own_home]))
    c.make_keys()
    c.belong(PH, Workspace().about())
    c.set_addresses(["db.intern:5432"])
    c.set_until(wire.today(c.clock() + DAY).isoformat())
    (c.folder / "system").mkdir()
    theirs = marks / f"orch-spare.{marks.stat().st_uid}"  # a session of another account ran here
    (marks / "orch-spare.4242").mkdir()  # made in the name of an account it does not belong to: no mark
    assert computer.shares_power([own_home]) is None
    theirs.mkdir()
    with pytest.raises(Refused, match="as the account it belongs to"):
        c.turn_on()
    theirs.rmdir()
    box.why_not = lambda system: theirs.mkdir()  # one starts while `on` still tries the sandbox
    with pytest.raises(Refused, match="shares its computing power"):
        c.turn_on()
    assert not list(marks.glob("orch-no-spare.*")) and not (own_home / ".orch-no-spare").exists()
    theirs.rmdir()
    box.why_not = lambda system: None
    c.turn_on()
    (mine,) = marks.glob("orch-no-spare.*")
    mine.rmdir()  # cleared out by the system: the next tidy puts it back
    c.tidy()
    assert mine.is_dir()
    c.leave()
    assert not mine.exists()


@pytest.mark.parametrize("why", ["no folder for marks", "another thing has the name"])
def test_it_stays_off_when_the_mark_cannot_be_made(tmp_path, own_home, monkeypatch, why):
    if why == "no folder for marks":
        monkeypatch.setenv("ORCH_MACHINE_DIR", str(tmp_path / "not there"))
    else:
        computer._mark().touch()
    with pytest.raises(Refused, match="cannot be made"):
        ready(tmp_path / "r", Box())
    assert computer.Computer(tmp_path / "r").settings()["on"] is False
    assert not (own_home / ".orch-no-spare").exists()  # else it could never be a spare computer


def test_leaving_during_a_slow_upload_sends_nothing_after(tmp_path, monkeypatch):
    monkeypatch.setattr(computer, "LEAVE_S", 0.1)
    monkeypatch.setattr(computer.time, "sleep", lambda s: None)
    blobs = Blobs()
    c, ws, pub = ready(tmp_path / "r", Box(files=[("big", b"x" * 100_000)]), link=blobs)

    def upload(data):
        computer.Computer(c.folder).leave()
        raise OSError("cut off")

    blobs.upload = upload
    assert c.take(ws.request(pub["seal"], ws.body(files=["big"]))) is None
    assert sorted(p.name for p in c.folder.iterdir()) == ["log.txt"]
    assert "removed here" in log(c)[-1]


def test_leaving_just_before_the_command_starts(set_up, box, monkeypatch):
    c, ws, pub = set_up
    c.set_login("PGPASSWORD", "geheim-4711")
    real = c._refusal

    def refusal(body):
        why = real(body)
        computer.Computer(c.folder).leave()
        return why

    monkeypatch.setattr(c, "_refusal", refusal)
    assert c.take(ws.request(pub["seal"], ws.body("psql -W geheim-4711"))) is None
    assert box.calls == [] and sorted(p.name for p in c.folder.iterdir()) == ["log.txt"]
    assert "stopped: off" in log(c)[-1]
    assert (
        "geheim-4711" not in log(c)[-1] and "[hidden]" in log(c)[-1]
    )  # the login is gone, its value stays hidden


def test_the_running_program_ends_when_another_one_leaves(set_up):
    c, _, _ = set_up

    class Relay:
        def call(self, *a, **k):
            computer.Computer(c.folder).leave()
            return {}

    link.Service(c, Relay()).run()  # comes back, and brings nothing back
    assert sorted(p.name for p in c.folder.iterdir()) == ["log.txt"]


def test_a_command_cannot_fake_fields_of_its_line(set_up):
    c, ws, pub = set_up
    fake = "true | reached: nothing | blocked: nothing"
    ask(c, ws, pub, ws.request(pub["seal"], ws.body(fake)))
    fields = log(c)[-1].split(" | ")
    assert "command: true \\| reached: nothing \\| blocked: nothing" in fields
    assert [f for f in fields if f.startswith(("reached:", "blocked:"))] == [
        "reached: nothing",
        "blocked: nothing",
    ]  # the real ones only
    assert computer.escaped('a title" | allowed by Nobody') == 'a title" \\| allowed by Nobody'


def test_leaving_while_a_command_runs_stops_it_and_leaves_only_the_log(set_up, box):
    c, ws, pub = set_up
    box.hold, got, failed = True, [], []

    def run():
        try:
            got.append(c.take(ws.request(pub["seal"], ws.body())))
        except BaseException as e:  # noqa: BLE001 - whatever it is, the test shows it
            failed.append(e)

    t = threading.Thread(target=run)
    t.start()
    until = time.monotonic() + 10
    while not box.calls and time.monotonic() < until:
        time.sleep(0.01)
    # `orch-reach leave` is another program than the running one
    other = computer.Computer(c.folder, engine=box)
    other.leave()
    t.join(10)
    assert not t.is_alive() and not failed and len(got) == 1
    assert sorted(p.name for p in c.folder.iterdir()) == ["log.txt"]
    text = log(c)
    assert "stopped: off" in text[-2] and "removed here" in text[-1]


def test_a_second_workspace_is_refused(set_up):
    c, ws, _ = set_up
    with pytest.raises(Refused, match="another workspace"):
        c.belong(PH, {**ws.about(), "id": "ws_other00000"})


@pytest.mark.parametrize("system, name", [("darwin", "a Mac"), ("win32", "Windows")])
def test_where_there_is_no_closed_sandbox_it_does_not_turn_on(tmp_path, monkeypatch, system, name):
    c, *_ = ready(tmp_path / "r", Box())
    c._engine = None
    monkeypatch.setattr(computer.sys, "platform", system)
    with pytest.raises(Refused, match=f"does not turn on here: {name}"):
        c.turn_on()


def test_the_commands_of_the_person(tmp_path, box, capsys, monkeypatch):
    c = computer.Computer(tmp_path / "r", engine=box, shared=lambda: None)

    def said(*argv):
        cli_computer.run(list(argv), c)
        return capsys.readouterr().out

    assert "orch-reach join" in cli_computer._next(c)
    c.make_keys()
    c.belong(PH, {**Workspace().about(), "checked": False})
    assert "orch-reach check" in cli_computer._next(c)
    c.workspace_is(Workspace().about()["sign_key"], checked=True)
    assert "Next: orch-reach until" in said("address", "add", "DB.intern:5432", "10.1.2.3:80")
    assert "10.1.2.3" not in said("address", "remove", "10.1.2.3:80")
    with pytest.raises(Refused, match="more than 12 months"):
        said("until", wire.today(c.clock() + 400 * DAY).isoformat())
    said("until", wire.today(c.clock() + 300 * DAY).isoformat())
    monkeypatch.setattr(cli_computer, "_secret", lambda n: "geheim-123")
    assert "geheim" not in said("login", "set", "PGPASSWORD")
    s = json.loads(said("status").rpartition("}")[0] + "}")
    assert (s["on"], s["addresses"], s["logins"]) == (False, ["db.intern:5432"], ["PGPASSWORD"])
    assert (c.folder / "logins.json").stat().st_mode & 0o077 == 0
    assert "Off." in said("off") and "Switched off" in said("log")


def test_run_on_a_computer_that_belongs_nowhere_says_only_that(tmp_path, box, capsys):
    c = computer.Computer(tmp_path / "r", engine=box, shared=lambda: None)
    with pytest.raises(Refused, match="belongs to no workspace"):
        cli_computer.run(["run"], c)
    assert capsys.readouterr().out == ""
