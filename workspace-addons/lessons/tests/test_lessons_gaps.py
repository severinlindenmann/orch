import json
from datetime import UTC, datetime

import pytest
from conftest import jrun

from orch_lessons import store, view


def _write(ws, name, body):
    d = ws / ".orch" / "addons" / "lessons"
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(body, encoding="utf-8", newline="")
    return d / name


def _lesson(extra="", at="2026-11-15T18:02:11Z", by="agent:claude", text="A lesson."):
    return f"---\nby: {by}\nat: {at}\n{extra}---\n{text}\n"


def test_the_page_says_a_day_in_words_and_falls_back_on_a_bad_date():
    now = datetime.now(UTC)
    assert view._day(now.strftime("%Y-%m-%dT%H:%M:%SZ")) == "today"
    assert view._day(f"{now.year - 1}-11-15T12:00:00Z") == f"15 November {now.year - 1}"
    other = 3 if now.month != 3 else 5  # a day of this year that is not today
    assert view._day(f"{now.year}-{other:02}-09T12:00:00Z") == ("9 March" if other == 3 else "9 May")
    assert view._day("no time at all") == store.local_day("no time at all")


def test_ticket_label_never_crashes_on_odd_ticket_files(ws):
    tickets = ws / ".orch" / "tickets"
    (tickets / "t_listed1.json").write_text("[1, 2]", encoding="utf-8")
    (tickets / "t_broken1.json").write_text("{nope", encoding="utf-8")
    (tickets / "t_nokey01.json").write_text(json.dumps({"id": "t_nokey01"}), encoding="utf-8")
    assert view._ticket(ws, "t_abc123")["key"] == "DM1-12"
    for tid in ("t_listed1", "t_broken1", "t_nokey01", "t_missing1"):
        assert view._ticket(ws, tid) == {"id": tid, "title": tid}


def test_view_shows_at_most_50_and_counts_all(cli, ws):
    for i in range(55):
        _write(ws, f"l_{i:06d}.md", _lesson(at=f"2026-11-15T10:00:{i:02d}Z", text=f"Short {i}."))
    _, v = jrun(cli, "view")
    assert len(v["blocks"]) == 1
    block = v["blocks"][0]
    assert block["count"] == 55 and len(block["items"]) == 50
    assert block["items"][0]["title"] == "Short 54."
    assert block["page"] == {"at": 1, "of": 2, "from": 0}
    assert "notice" not in v  # the pager under the list says where you are; no warning for a long list
    # ORCH-4802: the page's own Settings leads to the add-on list, no second head link
    assert "header" not in v
    _, v2 = jrun(cli, "view", "--page", "2")
    older = v2["blocks"][0]
    assert older["title"] == block["title"] and [i["title"] for i in older["items"]][-1] == "Short 0."
    assert all([a["action"]["args"]["verb"] for a in i["actions"]] == ["edit", "rm"] for i in older["items"])
    assert "empty" not in older and "empty" not in block
    # a page past the end (lessons were deleted meanwhile) is the last page; page 0 or below is the first
    assert jrun(cli, "view", "--page", "9")[1]["blocks"][0]["page"] == {"at": 2, "of": 2, "from": 50}
    assert jrun(cli, "view", "--page", "0")[1]["blocks"][0]["page"]["at"] == 1


def test_view_of_1500_long_lessons_stays_under_the_dashboard_cap_and_reaches_every_lesson(ws, monkeypatch):
    """ORCH-3614: 1,005 lessons were one 817 KB view, over the dashboard's 256 KB cap ("The answer was too large").
    A view now holds one page of 50, so it stays small for any number of lessons, and every lesson is on a page."""
    cap = 256 * 1024  # the dashboard's view cap (contracts/addon-manifest.md: max 256 KB stdout)
    tickets = ws / ".orch" / "tickets"
    tickets.mkdir(parents=True, exist_ok=True)
    (tickets / "t_src0001.json").write_text(
        json.dumps({"id": "t_src0001", "key": "ORCH-1", "title": "Ü" * 200}), encoding="utf-8"
    )
    for i in range(1500):
        _write(
            ws,
            f"l_{i:06d}.md",
            _lesson(
                extra="ticket: t_src0001\n",
                at=f"2026-11-{1 + i // 1440:02d}T{i // 60 % 24:02d}:{i % 60:02d}:00Z",
                text=f"{i:04d} " + "ä" * 195,  # the longest lesson (200 characters), two bytes each
            ),
        )
    data = store.load(ws)
    monkeypatch.setattr(store, "load", lambda root: data)  # read the 1,500 files once, not once per page
    seen = []
    first = view.build(ws)
    pages = first["blocks"][0]["page"]["of"]
    assert pages == 30 and first["blocks"][0]["count"] == 1500
    for k in range(1, pages + 1):
        v = first if k == 1 else view.build(ws, k)
        size = len(json.dumps(v, ensure_ascii=False).encode("utf-8"))
        assert size < cap // 2, (k, size)
        assert len(v["blocks"]) == 1 and v["blocks"][0]["page"] == {"at": k, "of": 30, "from": (k - 1) * 50}
        seen += [i["actions"][0]["action"]["args"]["target"] for i in v["blocks"][0]["items"]]
    assert len(seen) == len(set(seen)) == 1500


def test_view_with_few_lessons_keeps_one_list_and_no_head_link(cli, ws):
    _write(ws, "l_aaaaaa.md", _lesson(by="human:severin"))
    _, v = jrun(cli, "view")
    assert len(v["blocks"]) == 1 and "header" not in v
    assert "notice" not in v


def test_view_item_without_a_ticket_has_no_link(cli, ws):
    _write(ws, "l_aaaaaa.md", _lesson(by="human:severin"))
    _, v = jrun(cli, "view")
    item = v["blocks"][0]["items"][0]
    assert (
        "link" not in item
        and item["subtitle"].startswith("Added ")
        and item["subtitle"].endswith("by Severin")
    )


@pytest.mark.parametrize(
    "body",
    [
        "---\nby: agent:claude\nat: 2026-11-15T18:02:11Z\n",  # never closed
        _lesson(at="2026-11-15 18:02"),  # bad time
        _lesson(by="someone else"),  # bad actor
        _lesson(extra="ticket: nope\n"),
        _lesson(extra="changed_by: nobody\n"),
        _lesson(extra="changed_at: yesterday\n"),
        _lesson(extra="not a key value line\n"),
        _lesson(text=""),
        _lesson(text="x" * 201),
        _lesson(text="use a > b"),  # ORCH-3807: add refuses < and >, a hand edit must not slip one in
        _lesson(text="see <b>"),
    ],
)
def test_unreadable_lessons_are_counted_and_untouched(cli, ws, body):
    p = _write(ws, "l_bad000.md", body)
    _, data = jrun(cli, "list")
    assert data["lessons"] == [] and data["unreadable"] == 1 and data["bytes"] == 0
    _code, out, _ = cli("list")
    assert "could not be read" in out
    assert p.read_text(encoding="utf-8") == body


def test_same_second_lessons_list_the_newest_file_first(cli, ws):
    import os

    a = _write(ws, "l_aaaaaa.md", _lesson(text="Older."))
    b = _write(ws, "l_bbbbbb.md", _lesson(text="Newer."))
    os.utime(a, ns=(1, 1_000_000_000))
    os.utime(b, ns=(2, 2_000_000_000))
    _, data = jrun(cli, "list")
    assert [x["text"] for x in data["lessons"]] == ["Newer.", "Older."]


def test_symlinked_lessons_folder_is_refused(cli, ws, tmp_path):
    target = tmp_path / "elsewhere"
    target.mkdir()
    d = ws / ".orch" / "addons" / "lessons"
    d.parent.mkdir(parents=True)
    d.symlink_to(target, target_is_directory=True)
    code, out = jrun(cli, "add", "Never written.")
    assert code == 2 and "orch will not write there" in out["error"]
    assert list(target.iterdir()) == []


def test_no_workspace_and_bad_ids_are_refused_with_a_next_step(tmp_path, capsys):
    from orch_lessons.cli import main

    code = main(["--dir", str(tmp_path / "nothing"), "list", "--json"])
    assert code == 2 and "orch init" in json.loads(capsys.readouterr().out)["error"]


def test_get_and_remove_refuse_malformed_ids(ws):
    for bad in ("", "../x", "l_ABCDEF", "l_abc"):
        with pytest.raises(store.Refused):
            store.get(ws, bad)
        with pytest.raises(store.Refused):
            store.remove(ws, bad, "human:anna")


def test_edit_keeps_added_by_and_date_and_sets_changed(cli, ws):
    _, a = jrun(cli, "add", "Original.", "--by", "agent:claude")
    lid = a["lesson"]["id"]
    _, e = jrun(cli, "edit", lid, "Reworded.", "--by", "human:severin")
    les = e["lesson"]
    assert les["by"] == "agent:claude" and les["at"] == a["lesson"]["at"]
    assert les["changed_by"] == "human:severin" and les["changed_at"] >= les["at"]
    code, err = jrun(cli, "edit", "l_zzzzzz", "Nothing.")
    assert code == 2 and "No lesson" in err["error"]


def test_removing_an_unreadable_file_by_id_works(cli, ws):
    p = _write(ws, "l_bad000.md", "garbage")
    code, out = jrun(cli, "rm", "l_bad000")
    assert code == 0 and not p.exists() and "undo" not in out  # nothing readable to bring back


def test_invalid_actor_in_act_is_refused(cli, ws):
    _, a = jrun(cli, "add", "One.")
    code, raw, _ = cli("act", "edit", "--by", "nobody", "--value", "Two.", "--json", "--", a["lesson"]["id"])
    assert code == 2 and "agent:<tool>" in json.loads(raw)["error"]


def test_a_person_name_with_a_space_can_edit(cli, ws):
    """The dashboard acts as human:<sign-in name>, and a name may hold a space (ORCH-3472)."""
    _, a = jrun(cli, "add", "One.")
    code, e = jrun(cli, "edit", a["lesson"]["id"], "Two.", "--by", "human:Severin Lindenmann")
    assert code == 0, e
    assert e["lesson"]["changed_by"] == "human:Severin Lindenmann"
    assert store.valid_actor("human:Severin Lindenmann")
    assert not store.valid_actor("human: x") and not store.valid_actor("human:a\tb")


@pytest.fixture
def zurich(monkeypatch):
    import time

    if not hasattr(time, "tzset"):
        pytest.skip("no time.tzset on this OS")
    monkeypatch.setenv("TZ", "Europe/Zurich")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_one_local_day_in_the_list_and_on_the_page(cli, ws, zurich):
    # saved 10 Dec 00:30 in Zurich (UTC+1) = 9 Dec 23:30 UTC: both must say 2026-12-10, not the UTC day
    _write(ws, "l_aaaaaa.md", _lesson(at="2026-12-09T23:30:00Z", text="Late night lesson."))
    _write(ws, "l_bbbbbb.md", _lesson(at="2025-01-01T10:00:00Z", text="Old and never reviewed."))
    assert store.local_day("2026-12-09T23:30:00Z") == "2026-12-10"
    assert store.local_day("2026-07-01T22:30:00Z") == "2026-07-02"  # summer time, UTC+2
    code, out, _ = cli("list")
    assert code == 0
    assert "l_aaaaaa  2026-12-10  Late night lesson." in out
    assert "2026-12-09" not in out
    assert "l_bbbbbb  2025-01-01  Old and never reviewed.  [outdated: last reviewed 2025-01-01;" in out
    items = {i["title"]: i for i in view.build(ws)["blocks"][0]["items"]}
    assert items["Late night lesson."]["subtitle"] in (
        "Added 10 December by Claude",
        "Added 10 December 2026 by Claude",
    )
    assert items["Old and never reviewed."]["subtitle"] == (
        "Added 1 January 2025 by Claude · last reviewed 1 January 2025, check it still holds"
    )


def test_one_add_reads_the_lessons_once(cli, ws, monkeypatch):
    for i in range(20):
        _write(ws, f"l_{i:06d}.md", _lesson(at=f"2026-11-15T10:00:{i:02d}Z", text=f"Short {i}."))
    parsed, listed, loads = [], [], []
    real_parse, real_read, real_load = store._parse, store._read, store.load
    monkeypatch.setattr(store, "_parse", lambda p: parsed.append(p.name) or real_parse(p))
    monkeypatch.setattr(store, "_read", lambda r: listed.append(1) or real_read(r))
    monkeypatch.setattr(store, "load", lambda r: loads.append(1) or real_load(r))
    code, out, _ = cli("add", "A brand new lesson.", "--by", "agent:claude")
    assert code == 0 and out.startswith("Saved."), out
    assert len(listed) == 1  # the lessons were read once
    assert loads == []  # and no second load() for the AGENTS text, the result or the Next line
    assert len(parsed) == 20  # each existing file parsed once, the new one is not read back
    # the same text again: still one read, and the answer says nothing changed
    parsed.clear()
    listed.clear()
    code, out, _ = cli("add", "a brand new lesson.", "--by", "agent:claude")
    assert code == 0 and out.startswith("Already saved"), out
    assert len(listed) == 1 and len(parsed) == 21
    assert real_load(ws)["lessons"][0]["text"] == "A brand new lesson."


def test_add_gives_the_same_answer_as_a_fresh_load(cli, ws):
    for i in range(3):
        _write(ws, f"l_{i:06d}.md", _lesson(at=f"2026-11-15T10:00:{i:02d}Z", text=f"Short {i}."))
    row, added, data = store.add_loaded(ws, "New one.", "agent:claude", None)
    assert added and data == store.load(ws)
    assert row == data["lessons"][0] and row["shown"] is True


def test_a_hand_edited_lesson_with_angle_brackets_keeps_the_lessons_page(cli, ws, monkeypatch):
    """ORCH-3807: one lesson with < or > made the dashboard drop the whole view. It is left out and counted."""
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "dashboard" / "src"))
    from orch_dashboard.views import check_view

    jrun(cli, "add", "A good lesson.")
    _write(ws, "l_bad000.md", _lesson(text="use a > b"))
    v = view.build(ws)
    assert [i["title"] for i in v["blocks"][0]["items"]] == ["A good lesson."]
    assert "1 lesson file could not be read" in v["notice"]
    checked = check_view(v)
    assert checked is not None and checked["blocks"][0]["items"][0]["title"] == "A good lesson."


@pytest.mark.parametrize("verb", ["edit", "review", "rm"])
def test_edit_review_and_remove_wait_for_the_lessons_lock(cli, ws, monkeypatch, verb):
    """ORCH-3807: only add took the lock, so a review during an edit wrote the old text back."""
    monkeypatch.setattr(store._locked.__wrapped__, "__defaults__", (0.1,))
    _, out = jrun(cli, "add", "Held lesson.")
    lid = out["lesson"]["id"]
    p = ws / ".orch" / "addons" / "lessons" / f"{lid}.md"
    before = p.read_text(encoding="utf-8")
    lock = ws / ".orch" / "addons" / "lessons" / store.LOCK
    lock.write_text("", encoding="utf-8")  # another writer holds it right now
    call = {
        "edit": lambda: store.edit(ws, lid, "Changed lesson.", "human:severin"),
        "review": lambda: store.review(ws, lid, "human:severin"),
        "rm": lambda: store.remove(ws, lid, "human:anna"),
    }[verb]
    with pytest.raises(store.Refused, match="being saved"):
        call()
    assert p.read_text(encoding="utf-8") == before and lock.exists()
    lock.unlink()
    call()
    assert not lock.exists()
    assert (not p.exists()) if verb == "rm" else p.read_text(encoding="utf-8") != before


def test_the_lesson_limit_is_named_in_help_and_skill(capsys):
    # ORCH-3557: 26 refusals in a week for a lesson too long or with < >: the limit is named before it is hit
    from pathlib import Path

    from orch_lessons import cli

    skill = (Path(cli.__file__).parent / "skills" / "orch-lessons" / "SKILL.md").read_text(encoding="utf-8")
    assert cli.LIMIT_LINE in skill
    assert str(store.MAX_TEXT) in cli.LIMIT_LINE and "< or >" in cli.LIMIT_LINE
    for cmd in ("add", "edit"):
        with pytest.raises(SystemExit):
            cli.main([cmd, "--help"])
        assert cli.LIMIT_LINE in " ".join(capsys.readouterr().out.split())
    with pytest.raises(store.Refused, match=f"at most {store.MAX_TEXT} characters"):
        store.clean_text("x" * (store.MAX_TEXT + 1))
    assert store.clean_text("x" * store.MAX_TEXT)
    with pytest.raises(store.Refused, match="< and >"):
        store.clean_text("a <b> c")
