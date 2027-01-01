"""ORCH-4728: only fitting lessons, repeats merge, lessons reach the place that fixes the cause, and they leave."""

import json
import os
import threading
from datetime import UTC, datetime, timedelta

import pytest
from conftest import CONTRACTS, jrun, validator

from orch_lessons import flow, journal, match, store, view

LIST = CONTRACTS / "addons" / "lessons" / "list.schema.json"
VIEW = CONTRACTS / "addon-view.schema.json"
PICTURE = "orch ask --before/--after/--file take ticket files as artifacts/NAME (a plain .orch/tickets path is refused)."
PICTURE2 = "orch ask --before/--after/--file: give a ticket's own file as artifacts/NAME; a .orch/tickets path is refused."


def folder(ws):
    return ws / ".orch" / "addons" / "lessons"


def ago(days):
    return (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def ticket(ws, tid="t_abc123", **data):
    (ws / ".orch" / "tickets" / f"{tid}.json").write_text(
        json.dumps({"id": tid, "key": "DM1-12", "title": "Work", **data}), encoding="utf-8"
    )


def put(ws, lid, text, at="2026-11-15T10:00:00Z", extra=""):
    folder(ws).mkdir(parents=True, exist_ok=True)
    (folder(ws) / f"{lid}.md").write_text(
        f"---\nby: agent:claude\nat: {at}\n{extra}---\n{text}\n", encoding="utf-8"
    )


def asked(cli, *more):
    return jrun(cli, "ticket-text", "t_abc123", *more)[1]["text"]


# --- the same lesson again


def test_nearly_the_same_lesson_is_counted_not_added(cli, ws):
    _, a = jrun(cli, "add", PICTURE)
    _, b = jrun(cli, "add", PICTURE2)
    assert b["added"] is False and b["lesson"]["id"] == a["lesson"]["id"] and b["lesson"]["times"] == 2
    assert b["lesson"]["text"] == PICTURE and "Counted once more" in b["next"]
    _, data = jrun(cli, "list")
    validator(LIST).validate(data)
    assert len(data["lessons"]) == 1


@pytest.mark.parametrize(
    "a, b",
    [
        ("Always push the release tag with force from the build folder.",
         "Never push the release tag with force from the build folder."),
        ("Mark the pull request ready before the last push of the branch.",
         "Mark the pull request ready after the last push of the branch."),
        ("The preview server for the shop listens on port 8786 here.",
         "The preview server for the shop listens on port 8790 here."),
        ("Turn the mail filter on when the import of the customer list runs.",
         "Turn the mail filter off when the import of the customer list runs."),
        ("Den Bericht vor dem Versand an Kunden freigeben lassen.",
         "Den Bericht nicht vor dem Versand an Kunden freigeben lassen."),
        ("Lesson one.", "Lesson two."),
    ],
)  # fmt: skip
def test_opposites_other_numbers_and_short_lines_stay_two(cli, a, b):
    jrun(cli, "add", a)
    assert jrun(cli, "add", b)[1]["added"] is True


def test_two_helpers_with_the_same_lesson_lose_no_count(ws):
    ts = [threading.Thread(target=store.add, args=(ws, t, "agent:a", None)) for t in [PICTURE, PICTURE2] * 4]
    [t.start() for t in ts]
    [t.join() for t in ts]
    rows = store.load(ws)["lessons"]
    assert len(rows) == 1 and rows[0]["times"] == 8


def test_old_lists_are_merged_once_and_can_be_brought_back(cli, ws):
    put(ws, "l_older1", PICTURE, "2026-11-01T10:00:00Z")
    put(ws, "l_newer1", PICTURE2, "2026-12-01T10:00:00Z")
    put(ws, "l_other1", "The customer list lives in the sales folder of 2026.")
    asked(cli)
    rows = {r["id"]: r for r in store.load(ws)["lessons"]}
    assert set(rows) == {"l_newer1", "l_other1"} and rows["l_newer1"]["times"] == 2
    kept = (folder(ws) / "archive" / "l_older1.md").read_text(encoding="utf-8")
    assert PICTURE in kept and "archived_why: same as l_newer1" in kept
    code, back = jrun(cli, "restore", "l_older1")
    assert code == 0 and back["lesson"]["text"] == PICTURE
    asked(cli)  # merged once only: what a person brought back stays
    assert len(store.load(ws)["lessons"]) == 3
    assert jrun(cli, "restore", "l_older1")[0] == 2


def test_a_slow_merge_goes_on_at_the_next_ticket(cli, ws, monkeypatch):
    put(ws, "l_older1", PICTURE, "2026-11-01T10:00:00Z")
    put(ws, "l_newer1", PICTURE2, "2026-12-01T10:00:00Z")
    monkeypatch.setattr(flow, "MERGE_SECONDS", -1)
    asked(cli)
    assert len(store.load(ws)["lessons"]) == 2
    monkeypatch.setattr(flow, "MERGE_SECONDS", 3)
    asked(cli)
    assert [r["id"] for r in store.load(ws)["lessons"]] == ["l_newer1"]


# --- what a ticket gets


def test_a_ticket_gets_only_what_fits_at_most_five(cli, ws):
    ends = "again tonight|because labels vanish|unless rebased|while drafting|if reviewers object|on forks"
    for i, end in enumerate(ends.split("|")):
        put(
            ws,
            f"l_queue{i}",
            f"Merge queue drops a pull request {end}, see {'abcdef'[i] * 5} {'uvwxyz'[i] * 5}.",
        )
    put(ws, "l_photo1", "Photo import needs the album name in capital letters.")
    ticket(ws, title="Merge queue drops a pull request", note="It has no checks.")
    text = asked(cli)
    assert text.startswith(flow.HEAD) and text.count("\n- ") == 5 and "Photo" not in text
    assert len(text.encode()) <= flow.TEXT_CAP
    ticket(ws, title="Order new chairs")
    assert asked(cli) == ""
    ticket(ws, title="Photo import: album name")
    assert "[l_photo1]" in asked(cli) and "Merge queue" not in asked(cli)
    _, out = jrun(cli, "for", "DM1-12")
    assert [r["id"] for r in out["lessons"]] == ["l_photo1"]


def test_long_lessons_stay_whole_and_under_the_cap(cli, ws):
    for i in range(6):
        put(ws, f"l_long0{i}", (f"Umlaut export breaks {'xyzuvw'[i] * 5} " + "ü" * 200)[:200])
    ticket(ws, title="Umlaut export breaks")
    text = asked(cli)
    assert len(text.encode()) <= flow.TEXT_CAP
    assert all(line.endswith("]") for line in text.splitlines()[1:])


def test_the_start_list_is_short_and_holds_what_fits_most(cli, ws):
    for i in range(30):
        put(ws, f"l_{i:06d}", f"Topic{i} " + f"word{i} " * 12, f"2026-11-15T10:00:{i:02d}Z")
    for n in range(3):
        journal.write(ws, "fit", ago(1), ticket=f"t_{n:06d}", ids=["l_000002"])
    store.sync_agents_text(ws)
    text = (folder(ws) / "AGENTS-extra.md").read_text(encoding="utf-8")
    assert len(text.encode()) <= 1024
    assert text.splitlines()[1].startswith("- Topic2 ") and text.splitlines()[2].startswith("- Topic29 ")
    shown = {r["id"] for r in store.load(ws)["lessons"] if r["shown"]}
    assert "l_000002" in shown and "l_000003" not in shown


# --- a mistake asks for a lesson


def back(text, at, qid="q1"):
    d = {"action": "send_back", "changes": [text], "words": {"text": "", "voice": []}}
    return {"id": qid, "answered_at": at, "decision": d}


def test_a_send_back_asks_once_for_a_lesson(cli, ws):
    ticket(ws, questions=[back("The totals\nare wrong again.", ago(1))])
    text = asked(cli, "--again")
    assert 'sent this back: "The totals are wrong again."' in text and "only if it would help" in text
    assert "--ticket t_abc123" in text and flow.HEAD not in text
    assert asked(cli, "--again") == ""
    ticket(ws, questions=[back("Old.", ago(30)), back("Merge failed on GitHub, please fix it", ago(1), "q2"),
                          back("", ago(1), "q3"), {"id": "q4", "decision": {"action": "approve"}}, "odd"])  # fmt: skip
    assert asked(cli, "--again") == ""


def test_the_ask_for_a_lesson_is_never_cut_off(cli, ws):
    for i in range(6):
        put(ws, f"l_long0{i}", (f"Umlaut export breaks {'xyzuvw'[i] * 5} " + "ü" * 200)[:200])
    ticket(ws, title="Umlaut export breaks", questions=[back("Wrong " * 60, ago(1))])
    text = asked(cli)
    assert text.startswith(flow.HEAD) and text.endswith("Else write none.")
    assert len(text.encode()) <= flow.TEXT_CAP


def test_an_empty_new_list_starts_with_the_starter_lessons_once(cli, ws):
    asked(cli)
    rows = store.load(ws)["lessons"]
    assert 1 <= len(rows) <= 10 and all(r["by"] == "agent:orch" for r in rows)
    assert all(store.clean_text(r["text"]) for r in rows)
    _, page = jrun(cli, "view")
    validator(VIEW).validate(page)
    assert all(b["type"] != "footnote" for b in page["blocks"])  # orch's own lessons are not "new"
    for r in rows:
        store.remove(ws, r["id"], "human:anna")
    asked(cli)
    assert store.load(ws)["lessons"] == []


# --- each lesson has a place


def test_use_it_adds_the_line_and_the_lesson_leaves(cli, ws, monkeypatch):
    (ws / "AGENTS.md").write_bytes("# Rules\r\n\r\nBe kind, Zoë.\r\n".encode())
    os.chmod(ws / "AGENTS.md", 0o664)
    _, a = jrun(cli, "add", "Offers go out with the logo of the customer.", "--target", "rules")
    lid = a["lesson"]["id"]
    assert "AGENTS.md" in a["next"] and f"orch lessons fixed {lid}" in a["next"]
    _, page = jrun(cli, "view")
    validator(VIEW).validate(page)
    first = page["blocks"][0]
    assert first["title"] == "Suggested changes" and [x["label"] for x in first["items"][0]["actions"]] == [
        "Use it",
        "Delete",
    ]
    assert page["blocks"][1]["count"] == 0  # not in the saved list as well
    code, raw, _ = cli("act", "use", "--by", "agent:claude", "--json", "--", lid)
    assert code == 2 and "person's click" in json.loads(raw)["error"]
    with monkeypatch.context() as m:  # a helper that types a person's name is still a helper
        m.setenv("ORCH_AGENT", "claude")
        code, raw, _ = cli("act", "use", "--by", "human:severin", "--json", "--", lid)
    assert code == 2 and (ws / "AGENTS.md").read_bytes().count(b"##") == 0
    code, raw, _ = cli("act", "use", "--by", "human:severin", "--json", "--", lid)
    assert code == 0 and json.loads(raw)["file"] == "AGENTS.md"
    body = (ws / "AGENTS.md").read_bytes().decode()
    assert body == (
        "# Rules\r\n\r\nBe kind, Zoë.\r\n\r\n## Lessons\r\n\r\n- Offers go out with the logo of the customer.\r\n"
    )
    if os.name != "nt":
        assert (ws / "AGENTS.md").stat().st_mode & 0o777 == 0o664
    assert store.load(ws)["lessons"] == [] and (folder(ws) / "archive" / f"{lid}.md").is_file()


def test_the_line_goes_to_the_end_of_an_existing_lessons_part():
    text = "# A\n\n## Lessons\n\n- one\n\n## More\n\nx\n"
    assert flow._with_line(text, "two") == "# A\n\n## Lessons\n\n- one\n- two\n\n## More\n\nx\n"
    assert flow._with_line(text, "one") == text
    assert flow._with_line("", "one") == "## Lessons\n\n- one\n"


PLACES = (
    "Offers carry the customer logo.",
    "Mail search needs quoted subjects.",
    "Invoices leave on Fridays only.",
    "Printer drivers live under tools.",
    "Calendar exports use Zurich time.",
    "Screenshots go into the shared folder.",
    "Passwords never appear inside reports.",
)


def test_a_place_that_cannot_be_used_never_loses_the_lesson(cli, ws, tmp_path):
    (ws / "tools").mkdir()
    (ws / "tools" / "README.md").write_text("Tool\n", encoding="utf-8")
    (tmp_path / "out.md").write_text("x\n", encoding="utf-8")
    (ws / ".orch" / "x.md").write_text("x\n", encoding="utf-8")
    _, a = jrun(cli, "add", "Subject search needs the quotes.", "--target", "tools/README.md")
    assert a["lesson"]["target"] == "tools/README.md"
    bad = ("none", "tools/none.md", "../out.md", str(tmp_path / "out.md"), ".orch/x.md", "x" * 400, "<id>")
    for n, target in enumerate(bad):
        code, got = jrun(cli, "add", PLACES[n], "--target", target)
        assert code == 0 and got["added"] and not got["lesson"].get("target"), target
        assert "without a place" in got["next"], target
    code, _out = jrun(cli, "fixed", a["lesson"]["id"])
    assert code == 0 and len(store.load(ws)["lessons"]) == len(bad)
    assert (ws / "tools" / "README.md").read_text(encoding="utf-8") == "Tool\n"


def test_a_script_folder_or_skill_name_goes_to_its_text_file(cli, ws):
    for folder_, name in (("tools", "README.md"), (".agents/skills/mail", "SKILL.md")):
        (ws / folder_).mkdir(parents=True)
        (ws / folder_ / name).write_text("x\n", encoding="utf-8")
    (ws / "tools" / "run.py").write_text("x\n", encoding="utf-8")
    cases = (
        ("tools/run.py", "tools/README.md"),
        ("tools", "tools/README.md"),
        ("mail", ".agents/skills/mail/SKILL.md"),
        (".agents/skills/mail", ".agents/skills/mail/SKILL.md"),
    )
    for n, (typed, stored) in enumerate(cases):
        code, got = jrun(cli, "add", PLACES[n], "--target", typed)
        assert code == 0 and got["lesson"]["target"] == stored, typed
        assert f"Filed under {stored}." in got["next"], typed


def test_a_skill_orch_links_into_a_workspace_never_loses_the_lesson(cli, ws):
    real = ws / ".orch" / "harness" / "skills" / "orch"
    real.mkdir(parents=True)
    (real / "SKILL.md").write_text("orch\n", encoding="utf-8")
    (ws / ".agents" / "skills").mkdir(parents=True)
    try:
        (ws / ".agents" / "skills" / "orch").symlink_to(real, target_is_directory=True)
    except OSError:
        pytest.skip("this system cannot make links")
    for n, typed in enumerate((".agents/skills/orch/SKILL.md", ".agents/skills/orch", "orch/none")):
        code, got = jrun(cli, "add", PLACES[n], "--target", typed)
        assert code == 0 and not got["lesson"].get("target"), typed
        assert ("--target orch" in got["next"]) is (typed != "orch/none"), typed
    assert (real / "SKILL.md").read_text(encoding="utf-8") == "orch\n"


def test_a_skill_only_in_an_agent_tools_folder_is_found_by_name(cli, ws):
    from orch.adapters import folder_switches

    links = [tool["skills_link"] for tool in folder_switches().values() if tool["skills_link"]]
    (ws / links[0] / "mail").mkdir(parents=True)
    (ws / links[0] / "mail" / "SKILL.md").write_text("x\n", encoding="utf-8")
    _, got = jrun(cli, "add", PLACES[0], "--target", "mail")
    assert got["lesson"]["target"] == f"{links[0]}/mail/SKILL.md"


def test_a_repeat_says_nothing_of_a_place_it_did_not_store(cli, ws):
    jrun(cli, "add", PLACES[0], "--target", "rules")
    _, got = jrun(cli, "add", PLACES[0], "--target", "none")
    assert got["added"] is False and "without a place" not in got["next"]


def test_orch_files_are_no_place_in_any_spelling(cli, ws):
    (ws / ".orch" / "x.md").write_text("x\n", encoding="utf-8")
    _, got = jrun(cli, "add", PLACES[0], "--target", ".ORCH/x.md")
    assert not got["lesson"].get("target")


def test_use_it_still_writes_only_to_a_text_file_of_this_workspace(cli, ws):
    (ws / "notes.md").write_text("x\n", encoding="utf-8")
    _, a = jrun(cli, "add", "Subject search needs the quotes.", "--target", "notes.md")
    (ws / "notes.md").unlink()
    with pytest.raises(store.Refused):
        flow.use(ws, a["lesson"]["id"], "human:sam")
    assert not (ws / "notes.md").exists()


def test_a_repeat_that_names_the_place_makes_it_a_suggestion(cli, ws):
    jrun(cli, "add", PICTURE)
    _, b = jrun(cli, "add", PICTURE2, "--target", "rules")
    assert b["added"] is False and b["lesson"]["target"] == "rules"
    assert view.build(ws)["blocks"][0]["title"] == "Suggested changes"


def test_orch_lessons_are_reported_once_and_only_where_reports_go(cli, ws, monkeypatch):
    from orch import cli_report

    sent = []

    def report(root, about, text, **kw):
        sent.append((about, text, kw))
        return {"ref": "r-1", "shared": {"to": "x"}}

    monkeypatch.setattr(cli_report, "report", report)
    monkeypatch.setattr(flow, "_may_report", lambda root: False)
    _, a = jrun(cli, "add", "orch ask hides the reason of a refused card.", "--target", "orch")
    assert sent == [] and "Reported" not in a["next"]
    monkeypatch.setattr(flow, "_may_report", lambda root: True)
    _, b = jrun(cli, "add", "orch ask hides the reason of a refused card.", "--target", "orch")
    assert "Reported" in b["next"]
    jrun(cli, "add", "orch ask hides the reason of a refused card.", "--target", "orch")
    jrun(cli, "add", "The coffee machine is on floor two.")
    assert len(sent) == 1 and sent[0][0] == "problem" and sent[0][2] == {"content": False}
    journal.path(ws).unlink()  # the log turned over: still not told twice
    jrun(cli, "add", "orch ask hides the reason of a refused card.", "--target", "orch")
    assert len(sent) == 1
    validator(LIST).validate(jrun(cli, "list")[1])
    assert len(store.load(ws)["lessons"]) == 2  # it stays: helpers need it until orch is fixed
    _, page = jrun(cli, "view")
    validator(VIEW).validate(page)
    assert page["blocks"][-1] == {
        "type": "footnote",
        "text": "Last 7 days: 2 new, 1 learned again.",
    }


def test_a_failed_report_never_stops_the_lesson(cli, monkeypatch):
    from orch import cli_report

    monkeypatch.setattr(flow, "_may_report", lambda root: True)
    monkeypatch.setattr(cli_report, "report", lambda *a, **k: 1 / 0)
    code, a = jrun(cli, "add", "orch ask hides the reason.", "--target", "orch")
    assert code == 0 and a["added"] is True and "Reported" not in a["next"]


def failing_relay(monkeypatch):
    """The relay is connected, but sharing a report fails while `down` holds True. Reports are real."""
    from orch import cli_report, diag, relay_problems

    down, tried = [True], []
    monkeypatch.setattr(diag, "_hider", lambda root: str)  # a test workspace has no key store to hide from

    def share(root, ref):
        tried.append(ref)
        if down[0]:
            raise relay_problems.Refused("The relay is not reachable.")
        return {"to": "x", "id": "p-1", "stayed": []}

    monkeypatch.setattr(flow, "_may_report", lambda root: True)
    monkeypatch.setattr(cli_report, "_relay_ready", lambda root: True)
    monkeypatch.setattr(relay_problems, "share", share)
    return down, tried


def reports(root):
    from orch import diag_report

    return sorted(p.name for p in diag_report.reports_dir(root).glob("r-*"))


def test_a_lesson_whose_sharing_fails_gets_one_report_shared_later(cli, ws, monkeypatch):
    down, tried = failing_relay(monkeypatch)
    _, a = jrun(cli, "add", "orch ask hides the reason of a refused card.", "--target", "orch")
    assert "Reported" not in a["next"] and len(reports(ws)) == 1
    jrun(cli, "add", "The coffee machine is on floor two.")
    jrun(cli, "add", "The printer needs a restart on Mondays.")
    [ref] = reports(ws)  # still the one report
    assert tried == [ref] * 3 and "sent" not in store.get(ws, a["lesson"]["id"])
    down[0] = False
    jrun(cli, "add", "The door code changes every month.")
    assert reports(ws) == [ref] and tried == [ref] * 4
    assert store.get(ws, a["lesson"]["id"])["sent"] == ref
    jrun(cli, "add", "The kitchen closes at six.")
    assert len(tried) == 4  # told once
    validator(LIST).validate(jrun(cli, "list")[1])


def test_a_saved_report_that_is_gone_is_not_made_again(cli, ws, monkeypatch):
    import shutil

    from orch import diag_report

    _, tried = failing_relay(monkeypatch)
    _, a = jrun(cli, "add", "orch ask hides the reason of a refused card.", "--target", "orch")
    [ref] = reports(ws)
    shutil.rmtree(diag_report.reports_dir(ws) / ref)  # the person deleted it
    jrun(cli, "add", "The coffee machine is on floor two.")
    assert reports(ws) == [] and tried == [ref]
    assert "sent" not in store.get(ws, a["lesson"]["id"])  # it never went out


def test_a_report_that_never_goes_out_holds_back_no_other(cli, ws, monkeypatch):
    from orch import relay_problems

    failing_relay(monkeypatch)
    _, a = jrun(cli, "add", "orch ask hides the reason of a refused card.", "--target", "orch")
    [bad] = reports(ws)

    def share(root, ref):
        if ref == bad:
            raise relay_problems.Refused("Never.")
        return {"to": "x", "id": "p-2", "stayed": []}

    monkeypatch.setattr(relay_problems, "share", share)
    _, b = jrun(cli, "add", "orch wait forgets the pull request after a restart.", "--target", "orch")
    assert "Reported" in b["next"] and "sent" in store.get(ws, b["lesson"]["id"])
    assert "sent" not in store.get(ws, a["lesson"]["id"]) and len(reports(ws)) == 2


def test_an_edited_lesson_is_reported_with_its_new_text(cli, ws, monkeypatch):
    from orch import diag_report

    down, tried = failing_relay(monkeypatch)
    _, a = jrun(cli, "add", "orch ask hides the reason Sam gave.", "--target", "orch")
    [old] = reports(ws)
    jrun(cli, "edit", a["lesson"]["id"], "orch ask hides the reason of a refused card.")
    down[0] = False
    jrun(cli, "add", "The coffee machine is on floor two.")
    ref = store.get(ws, a["lesson"]["id"])["sent"]
    assert ref != old and tried == [old, ref]
    assert "Sam" not in (diag_report.reports_dir(ws) / ref / "manifest.json").read_text(encoding="utf-8")


def test_the_same_refusal_twice_asks_once_for_a_lesson(cli, ws, monkeypatch):
    from orch import refusals

    monkeypatch.setattr(refusals, "twice", lambda root, tid: ["A summary has at most … characters."])
    text = asked(cli, "--again")
    assert (
        'more than once here: "A summary has at most … characters."' in text and "--ticket t_abc123" in text
    )
    assert asked(cli, "--again") == ""


def test_repeated_refusals_are_reported_with_the_next_lesson(cli, ws, monkeypatch):
    from orch import cli_report, diag_report, refusals, relay_problems

    row = {"text": "Ticket … is closed.", "times": 7, "tickets": 4, "by_helpers": 5, "workspaces": 2}
    answers, back, sent, shared = [[row], [], []], [], [], []
    monkeypatch.setattr(refusals, "due", lambda: answers.pop(0))
    monkeypatch.setattr(refusals, "untold", back.extend)
    monkeypatch.setattr(refusals, "here", lambda root, days: 9)
    monkeypatch.setattr(flow, "_may_report", lambda root: True)
    fail = [True]

    def report(root, about, text, **kw):
        sent.append(text)
        return {"ref": "r-1", **({"share_error": "offline"} if fail.pop() else {})}

    monkeypatch.setattr(cli_report, "report", report)
    monkeypatch.setattr(cli_report, "_relay_ready", lambda root: True)
    monkeypatch.setattr(diag_report, "is_kept", lambda path: True)
    monkeypatch.setattr(relay_problems, "share", lambda root, ref: shared.append(ref))
    jrun(cli, "add", "The coffee machine is on floor two.")
    assert back == [] and shared == []  # saved here: sent later, never made again (ORCH-6875)
    fail.append(False)
    jrun(cli, "add", "Parking tickets are paid at the desk.")
    jrun(cli, "add", "Plants get water on every Monday.")
    said = "Refused again and again on this computer: 7 times in 2 workspaces (5 by helpers, on 4 tickets)"
    assert sent == [f"{said}: Ticket … is closed."] and shared == ["r-1"] and back == []
    text = view.build(ws)["blocks"][-1]["text"]
    assert text == "Last 7 days: 3 new, 9 refused commands, 1 sent to orch."


# --- lessons leave


def test_a_lesson_that_fits_nothing_for_long_is_put_away(cli, ws, monkeypatch):
    monkeypatch.setattr(flow, "LEAVES_AFTER", 4)
    old = "2026-10-01T10:00:00Z"
    put(ws, "l_unused", "Gardening shears hang behind the shed door.", old)
    put(ws, "l_usedup", "Invoices need the order number in the subject line.", old)
    put(ws, "l_isnew1", "Parking tickets are paid at the front desk.", ago(0))
    put(ws, "l_starte", "Greenhouse windows close at six in winter.", old, "starter: yes\n")
    put(ws, "l_sugges", "Plumbing questions go to the caretaker first.", old, "target: rules\n")
    for n in range(4):
        journal.write(ws, "fit", ago(5), ticket=f"t_{n % 3:06d}", ids=[])
    journal.write(ws, "fit", ago(4), ticket="t_000001", ids=["l_usedup"])
    asked(cli)
    assert len(store.load(ws)["lessons"]) == 5  # three different tickets only
    journal.write(ws, "fit", ago(4), ticket="t_000009", ids=[])
    asked(cli)
    assert {r["id"] for r in store.load(ws)["lessons"]} == {"l_usedup", "l_isnew1", "l_starte", "l_sugges"}
    jrun(cli, "restore", "l_unused")
    asked(cli)
    assert "l_unused" in {r["id"] for r in store.load(ws)["lessons"]}


# --- the log


def test_the_log_skips_broken_lines_and_turns_over(ws, monkeypatch):
    journal.write(ws, "again", ago(1), id="l_aaaaaa")
    with journal.path(ws).open("ab") as f:
        f.write(b'\xff broken\n[1]\n{"k": 3, "at": 1}\n')
    monkeypatch.setattr(journal, "ROTATE_BYTES", 10)
    journal.write(ws, "again", ago(1), id="l_bbbbbb")
    assert [e["id"] for e in journal.read(ws)] == ["l_aaaaaa", "l_bbbbbb"]
    assert journal.path(ws).with_name("log.jsonl.1").is_file()


def test_1500_lessons_are_matched_and_merged_fast(ws):
    import time

    rows = [
        {"text": f"Topic{i} about part{i % 97} and room{i % 31} needs tool{i % 53} first."}
        for i in range(1500)
    ]
    t = time.perf_counter()
    index = match.Index(rows)
    index.fitting("part5 room5 tool5 topic5")
    index.twins(rows[3]["text"], 3)
    assert time.perf_counter() - t < 2


def test_a_refusal_goes_to_the_count_with_its_words_and_command(cli, ws, tmp_path, monkeypatch):
    """A repeated-refusal report names the refused command (#6821)."""
    from orch import refusals

    left = tmp_path / "refusal"
    left.touch()
    monkeypatch.setenv(refusals.HAND, str(left))
    monkeypatch.setenv("ORCH_ADDON", "lessons")
    assert cli("restore", "l_older1")[0] == 2
    said = json.loads(left.read_text(encoding="utf-8"))
    assert said["typed"] == "orch lessons restore …" and len(said["text"]) > 10
    assert "l_older1" not in str(said)


def test_reports_that_never_go_out_hold_back_no_other(ws, monkeypatch):
    from orch import cli_report, diag_report, relay_problems

    from orch_lessons import journal

    for n in range(5):
        journal.write(ws, "unsent", store.now(), n=1, ref=f"r-{n}")
    tried = []

    def share(root, ref):
        tried.append(ref)
        if ref != "r-4":
            raise RuntimeError("refused")

    monkeypatch.setattr(cli_report, "_relay_ready", lambda root: True)
    monkeypatch.setattr(diag_report, "is_kept", lambda path: not str(path).endswith("r-1"))  # deleted
    monkeypatch.setattr(relay_problems, "share", share)
    flow._share_saved(ws)
    assert tried == ["r-0", "r-2", "r-3"]
    flow._share_saved(ws)
    assert tried[3:] == ["r-4", "r-0", "r-2"]  # the one tried longest ago comes first
    flow._share_saved(ws)
    assert "r-4" not in tried[6:]  # sent once
