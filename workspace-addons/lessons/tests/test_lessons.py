import json
import os
import shlex
from pathlib import Path

from conftest import CONTRACTS, jrun, validator

from orch_lessons import store, view

LIST = CONTRACTS / "addons" / "lessons" / "list.schema.json"
VIEW = CONTRACTS / "addon-view.schema.json"


def extra(ws) -> Path:
    return ws / ".orch" / "addons" / "lessons" / "AGENTS-extra.md"


def agents(ws) -> str:
    return (ws / ".orch" / "harness" / "AGENTS.orch.md").read_text(encoding="utf-8")


def test_add_list_schema_and_agents_text(cli, ws):
    code, out = jrun(
        cli, "add", "Run the web tests with npm run test:web.", "--ticket", "DM1-12", "--by", "agent:claude"
    )
    assert code == 0 and out["added"] is True
    assert out["lesson"]["ticket"] == "t_abc123" and out["lesson"]["by"] == "agent:claude"
    assert "Helpers read it" in out["next"]
    code, out2 = jrun(cli, "add", "  run the WEB tests   with npm run test:web. ")
    assert out2["added"] is False and out2["lesson"]["id"] == out["lesson"]["id"]
    jrun(cli, "add", "The customer list lives in Sales/2026/customers.xlsx.", "--by", "agent:codex")
    code, data = jrun(cli, "list")
    validator(LIST).validate(data)
    assert data["shown"] == 2 and data["unreadable"] == 0 and len(data["lessons"]) == 2
    text = extra(ws).read_text(encoding="utf-8")
    assert text.startswith(store.HEADER) and text.count("\n- ") == 2
    assert "customers.xlsx" in agents(ws) and "npm run test:web" in agents(ws)
    assert "Write lessons." in agents(ws)


def test_edit_rm_and_act(cli, ws):
    _, a = jrun(cli, "add", "First lesson here.", "--by", "agent:claude")
    lid = a["lesson"]["id"]
    code, raw, _ = cli(
        "act", "edit", "--by", "human:severin", "--value", "Second wording.", "--json", "--", lid
    )
    e = json.loads(raw)
    assert (
        code == 0
        and e["lesson"]["text"] == "Second wording."
        and e["lesson"]["changed_by"] == "human:severin"
    )
    assert "Second wording." in agents(ws) and "First lesson" not in agents(ws)
    code, r = jrun(cli, "rm", lid)
    assert r["removed"] == lid and r["undo"] == {"verb": "restore", "target": lid}
    assert not extra(ws).exists() and "Second wording" not in agents(ws)
    code, err = jrun(cli, "rm", lid)
    assert code == 2 and "No lesson" in err["error"]
    code, raw, _ = cli("act", "rm", "--by", "human:x", "--json", "--", "l_zzzzzz")
    err = json.loads(raw)
    assert code == 2 and "orch lessons list" in err["error"]


def test_text_rules(cli):
    for bad, word in (
        ("", "Say what"),
        ("a\nb", "one plain line"),
        ("x" * 201, "200"),
    ):
        code, out = jrun(cli, "add", bad)
        assert code == 2 and word in out["error"]
    code, out = jrun(cli, "add", "ok", "--ticket", "t_nonexist1")
    assert code == 2 and "doesn't exist" in out["error"]
    code, out = jrun(cli, "add", "ok", "--by", "someone else")
    assert code == 2


def test_angle_brackets_are_saved_as_look_alikes(cli, ws, monkeypatch):
    """ORCH-6861: helpers write placeholders and arrows; the page takes no < or >, so they are swapped, not refused."""
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "dashboard" / "src"))
    from orch_dashboard.views import check_view

    text = "Run orch ticket show <id> -> read it; keep >= 2 and <= 5, a<b>c"
    code, a = jrun(cli, "add", text)
    assert code == 0
    assert a["lesson"]["text"] == "Run orch ticket show ‹id› → read it; keep ≥ 2 and ≤ 5, a‹b›c"
    code, again = jrun(cli, "add", text)
    assert code == 0 and not again["added"]
    code, b = jrun(cli, "edit", a["lesson"]["id"], "Set <dir>=x when a <= b -> c > d")
    assert code == 0 and b["lesson"]["text"] == "Set ‹dir›=x when a ≤ b → c › d"
    shown = view.build(ws)
    assert check_view(shown) is not None and "‹dir›" in shown["blocks"][0]["items"][0]["title"]


def test_the_length_limit_counts_the_saved_text(cli):
    code, _ = jrun(cli, "add", "a" + "->" * 101)  # 203 typed, 102 saved
    assert code == 0


def test_a_stored_key_with_angle_brackets_is_still_refused(cli, stored_keys):
    stored_keys["shop"] = "zq81<plain>looking->value-4471"
    code, out = jrun(cli, "add", "Use zq81<plain>looking->value-4471 for the shop.")
    assert code == 2 and "stored keys" in out["error"]
    _, a = jrun(cli, "add", "fine")
    code, out = jrun(cli, "edit", a["lesson"]["id"], "Use zq81<plain>looking->value-4471 now.")
    assert code == 2 and "stored keys" in out["error"]


def test_secret_is_refused_and_named(cli, ws):
    code, out = jrun(cli, "add", "The key is sk-ant-api03-" + "A1b2C3d4" * 6)
    assert code == 2 and "Remove it" in out["error"]
    assert not (ws / ".orch" / "addons" / "lessons").exists()
    _, a = jrun(cli, "add", "fine")
    code, out = jrun(cli, "edit", a["lesson"]["id"], "token ghp_" + "a1B2c3D4" * 5)
    assert code == 2


def test_a_stored_key_value_is_refused(cli, stored_keys):
    stored_keys["shop"] = "zq81-plain-looking-value-4471"
    code, out = jrun(cli, "add", "Use zq81-plain-looking-value-4471 for the shop.")
    assert code == 2 and "stored keys" in out["error"]


def test_scanner_that_cannot_run_refuses(cli, monkeypatch):
    from orch import phone_results

    monkeypatch.setattr(phone_results, "value_hider", lambda root: None)
    code, _out = jrun(cli, "add", "Anything.")
    assert code == 2


def test_cap_truncates_and_hints(cli, ws):
    ids = []
    for i in range(30):
        _, o = jrun(cli, "add", f"Lesson {i:02d} " + "ü" * 150)
        ids.append(o["lesson"]["id"])
    assert o["next"].startswith("Saved.")
    _, data = jrun(cli, "list")
    validator(LIST).validate(data)
    assert data["shown"] < 30 and data["bytes"] > store.CAP
    assert sum(1 for x in data["lessons"] if x["shown"]) == data["shown"]
    assert len(extra(ws).read_bytes()) <= store.CAP == 1024
    assert len(agents(ws).encode()) <= store.CAP + 200
    # newest first: the last added is shown
    assert data["lessons"][0]["text"].startswith("Lesson 29")
    _code, view = jrun(cli, "view")
    assert "notice" not in view  # a long list is fine: a ticket gets the lessons that fit it
    validator(VIEW).validate(view)


def test_same_tick_adds_stay_newest_first(cli, ws, monkeypatch):
    """A fast machine writes several lessons within one tick of the file system clock: same second in the file,
    same file time. The list still shows them newest first (it used to fall back to the random id)."""
    write = store._atomic_write

    def coarse_clock(path, data):
        write(path, data)
        if path.name != store.EXTRA:
            os.utime(path, ns=(1_700_000_000_000_000_000, 1_700_000_000_000_000_000))

    monkeypatch.setattr(store, "_atomic_write", coarse_clock)
    monkeypatch.setattr(store, "now", lambda: "2026-11-27T10:00:00Z")
    for i in range(12):
        jrun(cli, "add", f"Lesson {i:02d}")
    _, data = jrun(cli, "list")
    assert [x["text"] for x in data["lessons"]] == [f"Lesson {i:02d}" for i in reversed(range(12))]


def test_crlf_file_and_unreadable_skipped(cli, ws):
    d = ws / ".orch" / "addons" / "lessons"
    d.mkdir(parents=True)
    (d / "l_aaaaaa.md").write_bytes(
        b"---\r\nby: agent:claude\r\nat: 2026-11-15T18:02:11Z\r\nflavour: kept\r\n---\r\nCRLF lesson.\r\n"
    )
    (d / "l_bbbbbb.md").write_text("no front matter", encoding="utf-8")
    (d / "l_cccccc.md").write_bytes(b"\xff\xfe broken")
    (d / "notes.txt").write_text("x", encoding="utf-8")
    _, data = jrun(cli, "list")
    validator(LIST).validate(data)
    assert [x["text"] for x in data["lessons"]] == ["CRLF lesson."] and data[
        "unreadable"
    ] == 2  # notes.txt is no lesson file
    _, view = jrun(cli, "view")
    validator(VIEW).validate(view)
    assert view["notice"].startswith("2 lesson files could not be read") and view["notice_tone"] == "warn"
    jrun(cli, "edit", "l_aaaaaa", "Edited.")
    body = (d / "l_aaaaaa.md").read_text(encoding="utf-8")
    assert "flavour: kept" in body and "changed_at:" in body and "\r" not in body
    assert (d / "l_bbbbbb.md").read_text(encoding="utf-8") == "no front matter"  # never rewritten


def test_view_validates(cli, ws):
    (ws / ".orch" / "tickets" / "t_abc123.json").write_text(
        json.dumps({"id": "t_abc123", "key": "DM1-12", "title": "Fix the <web> tests"}), encoding="utf-8"
    )
    _, a = jrun(
        cli, "add", "Run tests with npm run test:web.", "--ticket", "t_abc123", "--by", "agent:claude"
    )
    _, view = jrun(cli, "view")
    validator(VIEW).validate(view)
    item = view["blocks"][0]["items"][0]
    assert (
        item["link"] == "t_abc123" and "from DM1-12" in item["subtitle"] and "by Claude" in item["subtitle"]
    )
    # the source ticket is a real link in the opened row (the accordion ignores `link`); plain text only
    assert item["tickets"] == [{"id": "t_abc123", "key": "DM1-12", "title": "Fix the web tests"}]
    assert view["blocks"][0]["title"] != "Lessons"  # the page heading already says Lessons
    assert "header" not in view  # ORCH-4802: Settings leads to the add-on list; no second head link
    assert item["actions"][0]["action"]["op"] == "addon.prompt"
    jrun(cli, "rm", a["lesson"]["id"])
    _, empty = jrun(cli, "view")
    validator(VIEW).validate(empty)
    assert empty["blocks"][0]["items"] == [] and empty["blocks"][0]["count"] == 0
    # D4 (owner, 26 Nov): the helper fills this page, so the empty page is the one sentence, with no step
    assert empty["blocks"][0]["empty"]["text"].endswith("Nothing to do for you.")
    assert "link" not in empty["blocks"][0]["empty"]


def test_a_deleted_lesson_comes_back_as_it_was_with_the_undo_its_answer_names(cli, ws):
    """ORCH-6585: Delete is one click on the page; its message has Undo."""
    _, a = jrun(cli, "add", "Ask Lea before the shop opens.", "--by", "agent:claude")
    lid = a["lesson"]["id"]
    code, raw, _ = cli("act", "rm", "--by", "human:anna", "--json", "--", lid)
    out = json.loads(raw)
    assert code == 0 and out["next"].startswith("Lesson deleted. ") and store.load(ws)["lessons"] == []
    assert "Ask Lea" not in agents(ws)  # no helper reads it
    back = out["undo"]
    code, raw, _ = cli("act", back["verb"], "--by", "human:anna", "--json", "--", back["target"])
    assert code == 0 and json.loads(raw)["next"].startswith("Back in the list.")
    row = store.load(ws)["lessons"][0]
    assert (row["id"], row["text"], row["by"], row["at"]) == (lid, "Ask Lea before the shop opens.", "agent:claude", a["lesson"]["at"])  # fmt: skip
    assert "Ask Lea" in agents(ws)


def test_actor_defaults(cli, ws, monkeypatch):
    monkeypatch.setenv("ORCH_AGENT", "claude")
    _, a = jrun(cli, "add", "From a helper.")
    assert a["lesson"]["by"] == "agent:claude"
    monkeypatch.delenv("ORCH_AGENT")
    _, b = jrun(cli, "add", "From a person.")
    assert b["lesson"]["by"].startswith(("human:", "agent:"))


def test_text_output_ends_with_next_step(cli):
    code, out, _ = cli("add", "Plain output.")
    assert code == 0 and out.strip().endswith("next start.")
    code, out, _ = cli("list")
    assert out.strip().splitlines()[-1].startswith("Next:")


def test_add_from_a_copy_writes_to_the_home(cli, ws, tmp_path, monkeypatch):
    copy = tmp_path / "copy"
    (copy / "sub").mkdir(parents=True)
    monkeypatch.chdir(copy / "sub")
    monkeypatch.setenv("ORCH_ROOT", str(ws))
    from orch_lessons.cli import main

    # the CLI is run by `orch` with --dir defaulting to ORCH_ROOT (the home), never the copy
    assert main(["--dir", os.environ["ORCH_ROOT"], "add", "From the copy.", "--json"]) == 0
    assert any((ws / ".orch" / "addons" / "lessons").glob("l_*.md"))
    assert not (copy / ".orch").exists()


def test_edit_to_another_lessons_text_is_refused(cli, ws):
    _, a = jrun(cli, "add", "Lesson one.")
    _, b = jrun(cli, "add", "Lesson two.")
    code, err = jrun(cli, "edit", b["lesson"]["id"], "lesson ONE.")
    assert code == 2 and a["lesson"]["id"] in err["error"]


def _backdate(ws, lid, at):
    p = ws / ".orch" / "addons" / "lessons" / f"{lid}.md"
    lines = p.read_text(encoding="utf-8").split("\n")
    p.write_text("\n".join(f"at: {at}" if x.startswith("at: ") else x for x in lines), encoding="utf-8")


def test_old_lesson_is_flagged_until_reviewed_or_edited(cli, ws):
    _, a = jrun(cli, "add", "Production servers are the old ones.")
    _, b = jrun(cli, "add", "Fresh lesson.")
    ia, ib = a["lesson"]["id"], b["lesson"]["id"]
    _backdate(ws, ia, "2026-01-01T00:00:00Z")
    _, data = jrun(cli, "list")
    validator(LIST).validate(data)
    by_id = {x["id"]: x for x in data["lessons"]}
    assert by_id[ia]["outdated"] is True and by_id[ib]["outdated"] is False
    _, out, _ = cli("list")
    old = next(x for x in out.splitlines() if x.startswith(ia))
    assert "2026-01-01" in old and "outdated" in old and f"orch lessons review {ia}" in old
    assert "outdated" not in next(x for x in out.splitlines() if x.startswith(ib))
    _, view = jrun(cli, "view")
    assert "check it still holds" in view["blocks"][0]["items"][1]["subtitle"]
    code, r = jrun(cli, "review", ia, "--by", "human:sev")
    assert code == 0 and r["lesson"]["outdated"] is False and r["lesson"]["reviewed_by"] == "human:sev"
    assert "Production servers" in store.get(ws, ia)["text"]
    _backdate(ws, ia, "2026-01-01T00:00:00Z")
    p = ws / ".orch" / "addons" / "lessons" / f"{ia}.md"
    p.write_text(p.read_text(encoding="utf-8").replace("reviewed_at:", "x_reviewed:"), encoding="utf-8")
    _, data = jrun(cli, "list")
    assert next(x for x in data["lessons"] if x["id"] == ia)["outdated"] is True
    jrun(cli, "edit", ia, "Production servers moved.")
    _, data = jrun(cli, "list")
    assert next(x for x in data["lessons"] if x["id"] == ia)["outdated"] is False


def test_two_adds_of_one_text_store_it_once(cli, ws):
    import threading

    from orch_lessons import store as st

    errs = []

    def go():
        try:
            st.add(ws, "Same lesson from two helpers.", "agent:a", None)
        except Exception as e:  # noqa: BLE001
            errs.append(e)

    ts = [threading.Thread(target=go) for _ in range(6)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert not errs
    assert len(list((ws / ".orch" / "addons" / "lessons").glob("l_*.md"))) == 1
    assert not (ws / ".orch" / "addons" / "lessons" / st.LOCK).exists()


def test_a_stale_lock_is_broken(cli, ws):
    d = ws / ".orch" / "addons" / "lessons"
    d.mkdir(parents=True)
    lock = d / store.LOCK
    lock.write_text("", encoding="utf-8")
    os.utime(lock, (1, 1))
    code, out = jrun(cli, "add", "After a crashed add.")
    assert code == 0 and out["added"] is True


def test_without_dir_the_workspace_comes_from_orch_root_or_the_walk_up(ws, tmp_path, monkeypatch, capsys):
    from orch_lessons.cli import main

    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)  # ORCH_ROOT (set by the ws fixture) wins over the folder we stand in
    assert main(["add", "Via ORCH_ROOT.", "--json"]) == 0
    monkeypatch.delenv("ORCH_ROOT")
    sub = ws / "deep" / "er"
    sub.mkdir(parents=True)
    monkeypatch.chdir(sub)  # no ORCH_ROOT: the walk up finds .orch
    assert main(["add", "Via walk-up.", "--json"]) == 0
    texts = [x["text"] for x in store.load(ws)["lessons"]]
    assert sorted(texts) == ["Via ORCH_ROOT.", "Via walk-up."] and not (elsewhere / ".orch").exists()


def test_view_notices_unreadable_and_hidden(cli, ws):
    d = ws / ".orch" / "addons" / "lessons"
    d.mkdir(parents=True)
    (d / "l_bbbbbb.md").write_text("no front matter", encoding="utf-8")
    for i in range(52):
        (d / f"l_{i:06d}.md").write_text(
            f"---\nby: agent:x\nat: 2026-11-15T18:{i // 60:02d}:{i % 60:02d}Z\n---\nL{i}\n", encoding="utf-8"
        )
    _, view = jrun(cli, "view")
    validator(VIEW).validate(view)
    assert len(view["blocks"][0]["items"]) == 50
    assert "1 lesson file could not be read" in view["notice"]
    # W-052 / ORCH-3614: the older ones are page 2 of the same list, asked for on their own, each with Edit and Delete
    assert view["blocks"][0]["page"] == {"at": 1, "of": 2, "from": 0}
    _, older = jrun(cli, "view", "--page", "2")
    validator(VIEW).validate(older)
    assert [(b["title"], len(b["items"])) for b in older["blocks"]] == [("Saved lessons", 2)]
    assert older["blocks"][0]["page"] == {"at": 2, "of": 2, "from": 50}
    assert [a["label"] for a in older["blocks"][0]["items"][0]["actions"]] == ["Edit", "Delete"]


def test_a_refused_lesson_prints_the_command_that_works(cli, ws):
    """ORCH-4719: on its own line, for the command line only; the text people see stays plain."""
    for text in ("x" * 201, "x" * 300):
        code, out = jrun(cli, "add", text)
        assert code == 2 and out["hint"].startswith("orch lessons add ") and "orch" not in out["error"]
        code, out = jrun(cli, *shlex.split(out["hint"])[2:])
        assert code == 0
