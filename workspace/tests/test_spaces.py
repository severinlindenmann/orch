"""ORCH-4222: spaces, one place per bigger topic. A space file per space (schema, locked writes), one `space`
field on tickets that sub-tickets follow, to-dos with stage and files, and the `orch space` commands."""

import json
import threading
from pathlib import Path

import jsonschema
import pytest
from fakes import helper_on

from orch import spaces, tickets
from orch.errors import Refused

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts"
BY = ("--by", "human:tester")


@pytest.fixture
def space_ok():
    schema = json.loads((CONTRACTS / "space.schema.json").read_text(encoding="utf-8"))
    v = jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())

    def _v(doc):
        errs = [f"{list(e.path)}: {e.message}" for e in v.iter_errors(doc)]
        assert not errs, errs
        assert not spaces.problems(doc)

    return _v


def ok(run, *argv):
    code, out, err = run(*argv, "--json", *BY)
    assert code == 0, err
    return json.loads(out)


def refused(run, *argv) -> str:
    code, _, err = run(*argv, *BY)
    assert code == 2, err
    return err


def ticket(proj, tid):
    return json.loads((proj / ".orch" / "tickets" / f"{tid}.json").read_text(encoding="utf-8"))


def space_file(proj, sid):
    return json.loads((proj / ".orch" / "spaces" / f"{sid}.json").read_text(encoding="utf-8"))


def new_space(run, name="World Trip 2026", *more):
    return ok(run, "space", "new", name, *more)["space"]


def test_new_space_file_follows_the_schema(proj, run, space_ok):
    sp = new_space(
        run, "World Trip 2026", "--goal", "Route and visas", "--ends", "2027-03-01", "--icon", "🌏"
    )
    doc = space_file(proj, sp["id"])
    space_ok(doc)
    assert doc["name"] == "World Trip 2026" and doc["ends"] == "2027-03-01" and doc["icon"] == "🌏"
    assert doc["log"][0]["text"] == "Made the space"
    assert spaces.resolve(proj, "world trip 2026")["id"] == sp["id"]  # a name in any case


@pytest.mark.parametrize(
    "argv, words",
    [
        (("space", "new", ""), "1 to 80"),
        (("space", "new", "A <b>"), "< or >"),
        (("space", "new", "Trip", "--ends", "next week"), "2027-03-01"),
        (("space", "new", "Trip", "--icon", "two words"), "emoji"),
    ],
)
def test_bad_space_fields_are_refused(proj, run, argv, words):
    assert words in refused(run, *argv)
    assert (
        not list((proj / ".orch" / "spaces").glob("s_*.json"))
        if (proj / ".orch" / "spaces").exists()
        else True
    )


def test_two_open_spaces_never_share_a_name(proj, run):
    new_space(run, "Thesis")
    assert "open already" in refused(run, "space", "new", "thesis")


def test_ticket_new_space_and_sub_tickets_follow_their_parent(proj, run, validate):
    sp = new_space(run)
    parent = ok(run, "ticket", "new", "Visas", "--space", "World Trip 2026")["id"]
    child = ok(run, "ticket", "new", "Japan visa", "--parent", parent)["id"]
    validate(ticket(proj, parent))
    assert ticket(proj, parent)["space"] == sp["id"]
    assert ticket(proj, child)["space"] == sp["id"]  # made under a parent: in its space
    other = new_space(run, "Thesis")
    assert "parent's space" in refused(run, "ticket", "new", "X", "--parent", parent, "--space", other["id"])
    code, out, _ = run("ticket", "show", parent)
    assert f"Space: World Trip 2026 ({sp['id']})" in out


def test_add_takes_sub_tickets_along_and_refuses_a_sub_ticket(proj, run, new_ticket, validate):
    sp = new_space(run)
    parent, loose = new_ticket("Visas"), new_ticket("Flights")
    child = ok(run, "ticket", "new", "Japan visa", "--parent", parent)["id"]
    assert "sub-ticket" in refused(run, "space", "add", sp["id"], child)
    out = ok(run, "space", "add", sp["id"], parent, loose, "--stage", "now")
    assert [a["id"] for a in out["added"]] == [parent, loose]
    for tid in (parent, child, loose):
        t = ticket(proj, tid)
        validate(t)
        assert t["space"] == sp["id"]
        assert t["history"][-1]["text"] == "Added to the space World Trip 2026"
    doc = space_file(proj, sp["id"])
    assert doc["stage"] == {parent: "now", loose: "now"} and doc["order"] == [parent, loose]
    other = new_space(run, "Thesis")
    assert "another space" in refused(run, "space", "add", other["id"], loose)


def test_remove_takes_the_family_out_and_keeps_the_tickets(proj, run, new_ticket):
    sp = new_space(run)
    parent = new_ticket("Visas")
    child = ok(run, "ticket", "new", "Japan visa", "--parent", parent)["id"]
    ok(run, "space", "add", sp["id"], parent)
    assert "sub-ticket" in refused(run, "space", "remove", sp["id"], child)
    ok(run, "space", "remove", sp["id"], parent)
    assert "space" not in ticket(proj, parent) and "space" not in ticket(proj, child)
    doc = space_file(proj, sp["id"])
    assert doc["stage"] == {} and doc["order"] == []
    assert ticket(proj, parent)["status"] == "open"  # still a ticket on the list


def test_move_a_ticket_to_another_space_with_its_sub_tickets(proj, run, new_ticket):
    a, b = new_space(run, "A"), new_space(run, "B")
    parent = new_ticket("Visas")
    child = ok(run, "ticket", "new", "Japan visa", "--parent", parent)["id"]
    ok(run, "space", "add", "A", parent, "--stage", "later")
    assert "moves with its parent" in refused(run, "space", "move", "A", child, "--to", "B")
    ok(run, "space", "move", "A", parent, "--to", "B")
    assert ticket(proj, parent)["space"] == b["id"] and ticket(proj, child)["space"] == b["id"]
    assert space_file(proj, a["id"])["stage"] == {}
    assert space_file(proj, b["id"])["stage"] == {parent: "later"}  # its stage comes along


def test_stage_and_order_moves(proj, run, new_ticket):
    sp = new_space(run)
    t = new_ticket("Flights")
    ok(run, "space", "add", sp["id"], t)
    ok(run, "space", "todo", sp["id"], "Ask about the visa")
    ok(run, "space", "move", sp["id"], t, "--stage", "idea")
    ok(run, "space", "move", sp["id"], "d1", "--stage", "now", "--before", t)
    doc = space_file(proj, sp["id"])
    assert doc["stage"][t] == "idea" and doc["todos"][0]["stage"] == "now"
    assert doc["order"] == ["d1", t]
    assert "now, next, later, idea" in refused(run, "space", "move", sp["id"], t, "--stage", "soon")
    assert "Say where to" in refused(run, "space", "move", sp["id"], t)


def test_parent_edit_keeps_sub_tickets_in_their_parents_space(proj, run, new_ticket):
    a = new_space(run, "A")
    in_a, loose, other = new_ticket("In A"), new_ticket("Loose"), new_ticket("Elsewhere")
    ok(run, "space", "add", "A", in_a)
    ok(run, "space", "new", "B")
    ok(run, "space", "add", "B", other)
    # a ticket of no space put under a parent of a space joins that space
    assert run("ticket", "edit", loose, "--parent", in_a, *BY)[0] == 0
    assert ticket(proj, loose)["space"] == a["id"]
    # a ticket of another space under it is refused, and nothing changed
    err = refused(run, "ticket", "edit", other, "--parent", in_a)
    assert "another space" in err and "parent" not in ticket(proj, other)


def test_todos_with_stage_files_done_and_delete(proj, run, space_ok):
    sp = new_space(run)
    (proj / "visa.txt").write_text("rules", encoding="utf-8")
    d = ok(run, "space", "todo", sp["id"], "Ask about the visa", "--stage", "now", "--file", "visa.txt")[
        "todo"
    ]
    assert d["id"] == "d1" and d["stage"] == "now" and d["files"] == ["visa.txt"]
    files = proj / ".orch" / "spaces" / sp["id"] / "files"
    assert (files / "visa.txt").read_text(encoding="utf-8") == "rules"
    d = ok(run, "space", "todo", sp["id"], "--item", "d1", "--file", "visa.txt", "--stage", "later")["todo"]
    assert d["files"] == ["visa.txt", "visa-2.txt"] and d["stage"] == "later"
    ok(run, "space", "done", sp["id"], "d1")
    assert space_file(proj, sp["id"])["todos"][0]["done"] is True
    ok(run, "space", "done", sp["id"], "d1", "--undo")
    assert space_file(proj, sp["id"])["todos"][0]["done"] is False
    space_ok(space_file(proj, sp["id"]))
    ok(run, "space", "remove", sp["id"], "d1")
    assert space_file(proj, sp["id"])["todos"] == [] and not list(files.iterdir())
    # a deleted to-do's id is never given again
    assert ok(run, "space", "todo", sp["id"], "Next one")["todo"]["id"] == "d2"


def test_todo_refusals(proj, run, new_ticket):
    sp = new_space(run)
    t = new_ticket("Flights")
    assert "not a file" in refused(run, "space", "todo", sp["id"], "X", "--file", "missing.txt")
    (proj / ".orch" / "kept.txt").write_text("x", encoding="utf-8")
    assert "inside .orch" in refused(run, "space", "todo", sp["id"], "X", "--file", ".orch/kept.txt")
    assert "finished on the ticket itself" in refused(run, "space", "done", sp["id"], t)
    assert "no to-do d9" in refused(run, "space", "done", sp["id"], "d9")
    assert space_file(proj, sp["id"])["todos"] == []


def test_a_secret_never_lands_in_a_space(proj, run):
    sp = new_space(run)
    key = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
    refused(run, "space", "todo", sp["id"], f"use {key}")
    refused(run, "space", "notes", sp["id"], f"token {key}")
    assert key not in (proj / ".orch" / "spaces" / f"{sp['id']}.json").read_text(encoding="utf-8")


def test_move_a_todo_with_its_files_to_another_space(proj, run):
    a, b = new_space(run, "A"), new_space(run, "B")
    (proj / "plan.md").write_text("# plan", encoding="utf-8")
    ok(run, "space", "todo", "A", "Plan it", "--file", "plan.md")
    ok(run, "space", "move", "A", "d1", "--to", "B", "--stage", "idea")
    assert space_file(proj, a["id"])["todos"] == []
    d = space_file(proj, b["id"])["todos"][0]
    assert d["text"] == "Plan it" and d["stage"] == "idea" and d["files"] == ["plan.md"]
    assert (proj / ".orch" / "spaces" / b["id"] / "files" / "plan.md").exists()
    assert not (proj / ".orch" / "spaces" / a["id"] / "files" / "plan.md").exists()


def test_notes_edit_finish_and_reopen(proj, run, new_ticket, monkeypatch):
    sp = new_space(run)
    ok(run, "space", "notes", sp["id"], "Budget 12000")
    ok(run, "space", "notes", sp["id"], "No night flights", "--add")
    assert space_file(proj, sp["id"])["notes"] == "Budget 12000\n\nNo night flights"
    ok(run, "space", "edit", sp["id"], "--goal", "See Japan", "--icon", "🗾")
    ok(run, "space", "edit", sp["id"], "--icon", "")
    doc = space_file(proj, sp["id"])
    assert doc["goal"] == "See Japan" and "icon" not in doc
    t = new_ticket("Flights")
    ok(run, "space", "add", sp["id"], t)
    helper_on(monkeypatch, lambda root, tid: tid == t)
    assert "See it: orch run status" in refused(run, "space", "finish", sp["id"])
    said = refused(run, "space", "finish", sp["id"], "--json")  # the page (ORCH-6731)
    assert "A helper works on" in said and "orch run" not in said
    helper_on(monkeypatch, lambda root, tid: False)
    ok(run, "space", "finish", sp["id"])
    assert ticket(proj, t)["space"] == sp["id"]  # open tickets keep their space
    assert ok(run, "space", "list")["spaces"] == []
    assert len(ok(run, "space", "list", "--all")["spaces"]) == 1
    assert "finished" in refused(run, "space", "add", sp["id"], new_ticket("More"))
    assert "finished" in refused(run, "space", "todo", sp["id"], "More")
    ok(run, "space", "reopen", sp["id"])
    assert "finished_at" not in space_file(proj, sp["id"])


def test_show_groups_rows_by_stage(proj, run, new_ticket):
    sp = new_space(run)
    parent = new_ticket("Visas")
    ok(run, "ticket", "new", "Japan visa", "--parent", parent)
    ok(run, "space", "add", sp["id"], parent, "--stage", "now")
    ok(run, "space", "todo", sp["id"], "Maybe Iceland", "--stage", "idea")
    ok(run, "space", "todo", sp["id"], "Pack", "--stage", "now")
    ok(run, "space", "done", sp["id"], "d2")
    v = ok(run, "space", "show", "World Trip 2026")
    assert [r["id"] for r in v["rows"]] == [parent, "d1", "d2"]
    assert v["rows"][0]["sub"][0]["title"] == "Japan visa"
    assert v["counts"] == {"tickets": 2, "tickets_open": 2, "todos": 2, "todos_open": 1, "proposed": 0}
    code, out, _ = run("space", "show", "World Trip 2026")
    lines = out.splitlines()
    assert lines.index("Now") < lines.index("Ideas") < lines.index("Done")
    assert any("Japan visa" in x and x.startswith("      ") for x in lines)
    assert "Next: " in out


def test_damaged_space_file_is_named_never_written_over(proj, run):
    sp = new_space(run)
    p = proj / ".orch" / "spaces" / f"{sp['id']}.json"
    p.write_text("{broken", encoding="utf-8")
    assert "damaged" in refused(run, "space", "todo", sp["id"], "X")
    assert p.read_text(encoding="utf-8") == "{broken"
    assert ok(run, "space", "list")["spaces"] == []  # the list leaves it out


def test_writers_at_once_lose_no_to_do(proj, run):
    sp = new_space(run)
    errors = []

    def add(n):
        try:
            for i in range(5):
                spaces.todo(proj, sp["id"], "human:tester", text=f"Item {n}-{i}")
        except Refused as e:  # a busy lock is the only allowed refusal
            errors.append(str(e))

    threads = [threading.Thread(target=add, args=(n,)) for n in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert not errors
    doc = space_file(proj, sp["id"])
    assert len(doc["todos"]) == 20 and len({d["id"] for d in doc["todos"]}) == 20
    assert doc["revision"] == 21


def test_hidden_tickets_never_join_a_space(proj, run):
    sp = new_space(run)
    t = tickets.create(proj, "Session", "human:tester")
    tickets.write(proj, {**tickets.load(proj, t["id"]), "session": "empty"})
    assert "not a ticket that can be in a space" in refused(run, "space", "add", sp["id"], t["id"])


def test_same_file_name_at_once_gets_two_files(proj, run):
    sp = new_space(run)
    for n in range(4):
        (proj / f"dir{n}").mkdir()
        (proj / f"dir{n}" / "visa.txt").write_text(f"copy {n}", encoding="utf-8")
    errors = []

    def add(n):
        try:
            spaces.todo(
                proj, sp["id"], "human:tester", text=f"T{n}", files=[str(proj / f"dir{n}" / "visa.txt")]
            )
        except Exception as e:  # any error, not only a refusal: a thread's crash would only be a warning
            errors.append(repr(e))

    threads = [threading.Thread(target=add, args=(n,)) for n in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert not errors
    doc = space_file(proj, sp["id"])
    names = [d["files"][0] for d in doc["todos"]]
    assert len(set(names)) == 4
    folder = proj / ".orch" / "spaces" / sp["id"] / "files"
    for d in doc["todos"]:  # every to-do keeps its own copy
        n = d["text"][1:]
        assert (folder / d["files"][0]).read_text(encoding="utf-8") == f"copy {n}"
    assert sorted(p.name for p in folder.iterdir()) == sorted(names)  # nothing half made is left


def test_reading_while_another_writes_never_says_damaged(proj, run):
    # ORCH-4343: on Windows a read that met the writer's rename was refused as a damaged file
    sp = new_space(run)
    errors, stop = [], threading.Event()

    def read():
        while not stop.is_set():
            try:
                spaces.load(proj, sp["id"])
            except Exception as e:
                errors.append(repr(e))
                return

    readers = [threading.Thread(target=read) for _ in range(3)]
    for th in readers:
        th.start()
    try:
        for i in range(40):
            spaces.todo(proj, sp["id"], "human:tester", text=f"Item {i}")
    finally:
        stop.set()
        for th in readers:
            th.join()
    assert not errors
    assert len(space_file(proj, sp["id"])["todos"]) == 40


def test_move_refuses_what_it_would_ignore(proj, run, new_ticket):
    new_space(run, "A")
    new_space(run, "B")
    parent = new_ticket("Visas")
    child = ok(run, "ticket", "new", "Japan visa", "--parent", parent)["id"]
    ok(run, "space", "add", "A", parent)
    assert "one at a time" in refused(run, "space", "move", "A", parent, "--to", "B", "--before", parent)
    assert "stands with its parent" in refused(run, "space", "move", "A", child, "--stage", "now")


def test_finish_looks_again_under_the_lock(proj, run, new_ticket, monkeypatch):
    sp = new_space(run)
    t = new_ticket("Flights")
    ok(run, "space", "add", sp["id"], t)
    looks = []

    def running(root, tid):  # quiet at the first look, a helper started before the write
        looks.append(tid)
        return len(looks) > 1

    helper_on(monkeypatch, running)
    assert "A helper works on" in refused(run, "space", "finish", sp["id"])
    assert "finished_at" not in space_file(proj, sp["id"])


def test_a_new_sub_ticket_follows_a_parent_that_moved_meanwhile(proj, run, new_ticket):
    a, b = new_space(run, "A"), new_space(run, "B")
    parent = new_ticket("Visas")
    ok(run, "space", "add", "A", parent)
    real_load = tickets.load
    moved = []

    def load(root, tid):  # the parent moves to B right after create read it
        t = real_load(root, tid)
        if tid == parent and not moved:
            moved.append(1)
            spaces.move(proj, "A", parent, "human:tester", to="B")
        return t

    import unittest.mock

    with unittest.mock.patch.object(tickets, "load", load):
        child = tickets.create(proj, "Japan visa", "human:tester", parent)
    assert ticket(proj, parent)["space"] == b["id"]
    assert ticket(proj, child["id"])["space"] == b["id"]
    assert a["id"] != b["id"]


def test_a_name_is_checked_under_the_names_lock(proj, run):
    errors, made = [], []

    def mk():
        try:
            made.append(spaces.create(proj, "Trip", "human:tester"))
        except Refused as e:
            errors.append(str(e))

    threads = [threading.Thread(target=mk) for _ in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert len(made) == 1 and all("open already" in e for e in errors)


def test_file_names_from_the_space_file_never_reach_outside(proj, run, space_ok):
    sp = new_space(run)
    ok(run, "space", "todo", sp["id"], "X")
    p = proj / ".orch" / "spaces" / f"{sp['id']}.json"
    doc = json.loads(p.read_text(encoding="utf-8"))
    victim = proj / "keep.txt"
    victim.write_text("mine", encoding="utf-8")
    doc["todos"][0]["files"] = ["../../../keep.txt"]
    p.write_text(json.dumps(doc), encoding="utf-8")
    assert "damaged" in refused(run, "space", "remove", sp["id"], "d1")
    assert victim.read_text(encoding="utf-8") == "mine"
    assert spaces.problems(doc) and not spaces.file_ok("..") and not spaces.file_ok("a/b")
    assert not spaces.file_ok("C:keep.txt") and not spaces.file_ok("a\\b") and spaces.file_ok("visa-2.txt")


def test_a_linked_files_folder_is_refused(proj, run, tmp_path_factory):
    sp = new_space(run)
    outside = tmp_path_factory.mktemp("outside")
    (proj / ".orch" / "spaces" / sp["id"]).mkdir()
    (proj / ".orch" / "spaces" / sp["id"] / "files").symlink_to(outside, target_is_directory=True)
    (proj / "visa.txt").write_text("x", encoding="utf-8")
    assert "is a link" in refused(run, "space", "todo", sp["id"], "X", "--file", "visa.txt")
    assert not list(outside.iterdir())


def test_files_folder_made_by_another_writer_at_the_same_moment(proj, run, monkeypatch):
    """Two to-dos with files at once: both see no files folder, one makes it first; the other goes on
    (it raised FileExistsError and lost its to-do on Windows)."""
    sp = new_space(run)
    (proj / "a.txt").write_text("a", encoding="utf-8")
    real_mkdir = Path.mkdir

    def raced(self, *a, **k):
        real_mkdir(self, *a, **k)  # the other writer made it a moment before
        if self.name == "files":
            raise FileExistsError(17, "File exists", str(self))

    monkeypatch.setattr(Path, "mkdir", raced)
    spaces.todo(proj, sp["id"], "human:tester", text="T", files=[str(proj / "a.txt")])
    monkeypatch.undo()
    doc = space_file(proj, sp["id"])
    assert [d["files"] for d in doc["todos"]] == [["a.txt"]]


def test_todo_note_and_taking_a_file_off(proj, run, space_ok):
    """ORCH-4224: the Space page's task panel keeps a note on a to-do and takes one of its files off again."""
    sp = new_space(run)
    (proj / "wall.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 16)
    (proj / "plan.txt").write_text("plan", encoding="utf-8")
    ok(run, "space", "todo", sp["id"], "Camera on the wall", "--file", "wall.png", "--file", "plan.txt")
    d = ok(
        run, "space", "todo", sp["id"], "--item", "d1", "--note", "No power outlet outside.\nSee the picture."
    )["todo"]
    assert d["note"] == "No power outlet outside.\nSee the picture." and d["files"] == [
        "wall.png",
        "plan.txt",
    ]
    assert ok(run, "space", "show", sp["id"])["rows"][0]["note"].startswith("No power outlet")
    space_ok(space_file(proj, sp["id"]))
    files = proj / ".orch" / "spaces" / sp["id"] / "files"
    d = ok(run, "space", "todo", sp["id"], "--item", "d1", "--remove-file", "wall.png")["todo"]
    assert d["files"] == ["plan.txt"] and not (files / "wall.png").exists() and (files / "plan.txt").exists()
    assert "no file called" in refused(
        run, "space", "todo", sp["id"], "--item", "d1", "--remove-file", "x.png"
    )
    assert "Name the to-do" in refused(run, "space", "todo", sp["id"], "New", "--remove-file", "plan.txt")
    d = ok(run, "space", "todo", sp["id"], "--item", "d1", "--note", "")["todo"]
    assert "note" not in d
    assert "<" in refused(run, "space", "todo", sp["id"], "--item", "d1", "--note", "<script>")


def test_a_full_todo_can_swap_one_file_for_another(proj):
    """Found by reading (round 3): a to-do that holds the most files it may refused "take this file off, add
    that one" in one change, though it holds no more files after it than before."""
    sp = spaces.create(proj, "Swap", "human:tester")
    for n in range(spaces.MAX_TODO_FILES + 1):
        (proj / f"f{n}.txt").write_text(f"file {n}", encoding="utf-8")
    full = [str(proj / f"f{n}.txt") for n in range(spaces.MAX_TODO_FILES)]
    _, d = spaces.todo(proj, sp["id"], "human:tester", text="T", files=full)
    new = str(proj / f"f{spaces.MAX_TODO_FILES}.txt")
    _, d = spaces.todo(proj, sp["id"], "human:tester", item=d["id"], files=[new], drop=["f0.txt"])
    assert len(d["files"]) == spaces.MAX_TODO_FILES
    assert "f0.txt" not in d["files"] and f"f{spaces.MAX_TODO_FILES}.txt" in d["files"]
    with pytest.raises(Refused, match="at most"):  # one more than it may hold is still refused
        spaces.todo(proj, sp["id"], "human:tester", item=d["id"], files=[str(proj / "f0.txt")])


def test_before_a_to_do_that_is_not_there_is_refused(proj, run, new_ticket):
    """ORCH-5014: `--before d99` was saved: the order kept the id of nothing."""
    sp = new_space(run)
    ok(run, "space", "todo", sp["id"], "Ask about the visa")
    before = space_file(proj, sp["id"])
    assert "no to-do d99" in refused(run, "space", "move", sp["id"], "d1", "--before", "d99")
    assert space_file(proj, sp["id"]) == before


def test_adding_a_ticket_again_keeps_its_stage(proj, run, new_ticket):
    """ORCH-5014: added again without --stage it went back to Next; with --stage it still moves."""
    sp = new_space(run)
    t = new_ticket("Flights")
    ok(run, "space", "add", sp["id"], t, "--stage", "now")
    ok(run, "space", "add", sp["id"], t)
    assert space_file(proj, sp["id"])["stage"] == {t: "now"}
    ok(run, "space", "add", sp["id"], t, "--stage", "later")
    assert space_file(proj, sp["id"])["stage"] == {t: "later"}
