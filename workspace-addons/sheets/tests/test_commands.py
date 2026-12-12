"""orch sheets list/new/get/set/range/history on a real budget workbook (ORCH-3170).

The budget is written by xlsxwriter, which writes files the way Excel does (shared strings, styles, relative part
paths): a 13-week travel budget on two tabs with number formats, cross-tab formulas and a total."""

import json
import os
import sys
import zipfile
from pathlib import Path

import pytest
import xlsxwriter

from orch_sheets import safety, store


@pytest.fixture
def ws(tmp_path, monkeypatch):
    """An empty workspace with one ticket (ORCH-7); helpers write as agent:claude. (Overrides conftest's ws.)"""
    root = tmp_path / "ws"
    (root / ".orch" / "tickets").mkdir(parents=True)
    (root / ".orch" / "tickets" / "t_abc123.json").write_text(
        json.dumps({"id": "t_abc123", "key": "ORCH-7"}), encoding="utf-8"
    )
    monkeypatch.setenv("ORCH_ROOT", str(root))
    for k in ("ORCH_RUN", "ORCH_BIN"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("ORCH_AGENT", "claude")
    return root


@pytest.fixture
def sheets(ws, capsys):
    """Run `orch sheets <args> --json` in-process: (exit code, parsed JSON)."""
    from orch_sheets.cli import main

    def run(*argv):
        code = main([*argv, "--json"])
        return code, json.loads(capsys.readouterr().out)

    return run


WEEKS = 13
CATEGORIES = [("Rooms", 420), ("Food", 280), ("Travel", 150), ("Fun", 90)]


def write_budget(
    path: Path, *, chart=False, comment=False, validation=False, table=False, shape=False
) -> Path:
    """The travel budget as Excel would save it; the flags add parts orch must refuse to write."""
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = xlsxwriter.Workbook(str(path))
    money = wb.add_format({"num_format": '#,##0.00 "CHF"'})
    bold = wb.add_format({"bold": True})
    plan = wb.add_worksheet("Plan")
    plan.write_row(0, 0, ["Category", "Per week"], bold)
    for i, (name, amount) in enumerate(CATEGORIES, start=1):
        plan.write_string(i, 0, name)
        plan.write_number(i, 1, amount, money)
    budget = wb.add_worksheet("Budget")
    budget.write_row(0, 0, ["Week", *[c for c, _ in CATEGORIES], "Total"], bold)
    for w in range(1, WEEKS + 1):
        budget.write_number(w, 0, w)
        for j in range(len(CATEGORIES)):
            budget.write_formula(w, 1 + j, f"=Plan!$B${j + 2}", money)
        budget.write_formula(w, 1 + len(CATEGORIES), f"=SUM(B{w + 1}:E{w + 1})", money)
    last = WEEKS + 1
    budget.write_string(last, 0, "All", bold)
    budget.write_formula(last, 5, f"=SUM(F2:F{last})", money)
    wb.define_name("Total_All", f"=Budget!$F${last + 1}")
    if chart:
        c = wb.add_chart({"type": "column"})
        c.add_series({"values": f"=Budget!$F$2:$F${last}"})
        budget.insert_chart("H2", c)
    if comment:
        budget.write_comment("A1", "weeks from the start")
    if validation:
        plan.data_validation("A2:A5", {"validate": "list", "source": ["Rooms", "Food", "Travel", "Fun"]})
    if shape:
        budget.insert_textbox("H20", "Remember the visa")
    if table:
        plan.add_table("D1:E3", {"columns": [{"header": "Name"}, {"header": "Amount"}]})
    wb.close()
    return path


WEEK_TOTAL = sum(a for _, a in CATEGORIES)  # 940


@pytest.fixture
def budget(ws, sheets):
    """sheets/travel-budget.xlsx: found in the sheets folder, never written by orch yet."""
    write_budget(ws / "sheets" / "travel-budget.xlsx")
    return ws / "sheets" / "travel-budget.xlsx"


def test_list_finds_a_file_in_the_sheets_folder(budget, sheets):
    code, out = sheets("list")
    assert code == 0
    assert [s["id"] for s in out["sheets"]] == ["travel-budget"]
    assert out["sheets"][0]["path"] == "sheets/travel-budget.xlsx"


def test_read_a_real_budget(budget, sheets):
    code, out = sheets("range", "travel-budget", "A1:F3", "--tab", "Budget", "--formulas")
    assert code == 0, out
    assert out["cells"][0] == ["Week", "Rooms", "Food", "Travel", "Fun", "Total"]
    assert out["cells"][1] == [1, 420, 280, 150, 90, WEEK_TOTAL]
    assert out["formulas"][1][5] == "=SUM(B2:E2)"
    assert out["formulas"][1][1] == "=Plan!$B$2"
    code, out = sheets("get", "travel-budget", "Budget!F15")
    assert code == 0, out
    assert out["value"] == WEEK_TOTAL * WEEKS
    assert out["formula"] == "=SUM(F2:F14)"
    assert out["shown"] == f"{WEEK_TOTAL * WEEKS:,}.00 CHF"
    code, out = sheets("range", "travel-budget", "B2:B2", "--tab", "budget", "--shown")
    assert out["shown"] == [["420.00 CHF"]]


def test_write_recalculates_across_tabs_and_keeps_formats(budget, sheets, ws):
    code, out = sheets("set", "travel-budget", "Plan!B2", "500")
    assert code == 0, out
    assert out["changed"] == ["B2"] and out["revision"] == 1
    assert out["backup"].startswith(".orch/addons/sheets/backups/travel-budget-")
    code, out = sheets("get", "travel-budget", "Budget!F15")
    assert out["value"] == (WEEK_TOTAL + 80) * WEEKS
    assert out["shown"] == f"{(WEEK_TOTAL + 80) * WEEKS:,}.00 CHF"
    assert out["revision"] == 1
    # The file Excel opens has the new cached values and still has both tabs and the defined name.
    names = zipfile.ZipFile(budget).read("xl/workbook.xml").decode()
    assert "Total_All" in names and 'name="Plan"' in names and 'name="Budget"' in names


def test_set_values_formula_and_shapes(budget, sheets):
    code, out = sheets("set", "travel-budget", "H1:I1", "--tab", "Budget", "--values", '["Note", 2]')
    assert code == 0, out
    assert out["values"] == {"H1": "Note", "I1": 2}
    code, out = sheets("set", "travel-budget", "I2:I3", "--tab", "Budget", "--values", "[1.5, true]")
    assert out["values"] == {"I2": 1.5, "I3": True}
    code, out = sheets("set", "travel-budget", "J1", "--tab", "Budget", "--formula", "I1*Total_All")
    assert code == 0, out
    assert out["values"] == {"J1": 2 * WEEK_TOTAL * WEEKS}
    code, out = sheets("set", "travel-budget", "J2", "--tab", "Budget", "--formula", "=1/0")
    assert out["errors"] == {"J2": "#DIV/0!"}
    code, out = sheets("set", "travel-budget", "H1:I1", "--tab", "Budget", "--values", "[1, 2, 3]")
    assert code == 2 and out["code"] == "invalid" and "1 row(s) by 2 column(s)" in out["error"]
    code, out = sheets("set", "travel-budget", "H1", "--tab", "Budget")
    assert code == 2 and "exactly one" in out["error"]
    # null clears; the same value again changes nothing and keeps the revision
    code, out = sheets("set", "travel-budget", "H1:I1", "--tab", "Budget", "--values", "[null, 2]")
    assert out["changed"] == ["H1"]
    rev = out["revision"]
    code, out = sheets("set", "travel-budget", "I1", "2", "--tab", "Budget")
    assert out["changed"] == [] and out["revision"] == rev


def test_revision_check_refuses_a_stale_writer(budget, sheets):
    assert sheets("set", "travel-budget", "Plan!B2", "1")[1]["revision"] == 1
    code, out = sheets("set", "travel-budget", "Plan!B3", "2", "--if-revision", "0")
    assert code == 2 and out["code"] == "conflict" and "revision 1" in out["error"]
    code, out = sheets("set", "travel-budget", "Plan!B3", "2", "--if-revision", "1")
    assert code == 0 and out["revision"] == 2


def test_backup_only_before_the_first_write(budget, sheets, ws):
    original = budget.read_bytes()
    first = sheets("set", "travel-budget", "Plan!B2", "1")[1]
    second = sheets("set", "travel-budget", "Plan!B3", "2")[1]
    assert "backup" in first and "backup" not in second
    assert (ws / first["backup"]).read_bytes() == original


def test_a_file_changed_outside_orch_is_a_new_revision_and_backed_up(budget, sheets, ws):
    import ironcalc

    assert sheets("set", "travel-budget", "Plan!B2", "1")[1]["revision"] == 1
    # Someone edits it in Excel (here: the engine directly, outside orch)
    m = ironcalc.load_from_xlsx(str(budget), "en", "UTC")
    m.set_user_input(0, 3, 2, "999")
    m.evaluate()
    budget.unlink()
    m.save_to_xlsx(str(budget))
    outside = budget.read_bytes()
    code, out = sheets("set", "travel-budget", "Plan!B5", "10")
    assert code == 0, out
    assert out["revision"] == 3  # 1 + the outside edit + this one
    assert "changed outside orch" in out["note"]
    assert (ws / out["backup"]).read_bytes() == outside
    code, got = sheets("get", "travel-budget", "Plan!B3")
    assert got["value"] == 999  # the outside edit is kept
    code, hist = sheets("history", "travel-budget")
    assert [c["what"] for c in hist["changes"]][:3] == ["cell", "file", "cell"]
    assert hist["changes"][1]["by"] == "outside"


@pytest.mark.parametrize(
    "flag,words",
    [
        ("chart", "charts"),
        ("comment", "comments"),
        ("validation", "dropdown lists"),
        ("table", "tables"),
        ("shape", "pictures or shapes"),
    ],
)
def test_refuses_to_write_files_with_parts_it_would_lose(ws, sheets, flag, words):
    path = write_budget(ws / "sheets" / "trip.xlsx", **{flag: True})
    before = path.read_bytes()
    code, out = sheets("set", "trip", "Plan!B2", "1")
    assert code == 2, out
    assert words in out["error"] and "Nothing was changed" in out["error"]
    assert path.read_bytes() == before
    assert not (ws / ".orch" / "addons" / "sheets" / "backups").exists()
    # reading still works where the engine can load it
    code, out = sheets("get", "trip", "Plan!A2")
    assert code == 0 and out["value"] == "Rooms"


def test_parts_names_every_kind_and_macros(tmp_path):
    path = write_budget(tmp_path / "all.xlsx", chart=True, comment=True, validation=True, table=True)
    assert safety.parts(path) == ["charts", "comments", "tables", "dropdown lists (data validation)"]
    with zipfile.ZipFile(path, "a") as z:
        z.writestr("xl/vbaProject.bin", b"x")
    assert "macros" in safety.parts(path)
    bad = tmp_path / "not.xlsx"
    bad.write_text("hello")
    assert safety.parts(bad) == ["it is not an Excel workbook (.xlsx)"]


def test_an_orch_saved_file_has_nothing_to_refuse(ws, sheets):
    sheets("new", "plain")
    sheets("set", "plain", "A1:B1", "--values", '["a", 1]')
    assert safety.parts(ws / "sheets" / "plain.xlsx") == []


def test_new_sheet_and_ticket_link(ws, sheets, monkeypatch):
    import subprocess

    calls = []

    def fake_run(argv, **kw):
        calls.append(argv)
        return subprocess.CompletedProcess(
            argv, 0, json.dumps({"id": "t_abc123", "key": "ORCH-7", "ext": {}}), ""
        )

    monkeypatch.setattr("orch_sheets.orchcli._run", fake_run)
    code, out = sheets("new", "Travel budget", "--ticket", "t_abc123", "--tab", "Budget", "--title", "Trip")
    assert code == 0, out
    assert out == {
        "sheet": "travel-budget",
        "file": "sheets/travel-budget.xlsx",
        "revision": 0,
        "ticket": "ORCH-7",
    }
    ext = next(c for c in calls if "ext" in c)
    ext = ext[ext.index("ext") :]
    assert ext[:4] == ["ext", "set", "t_abc123", "sheets"]
    assert json.loads(ext[4]) == {"sheet": "sheet/travel-budget", "sheets": ["travel-budget"]}
    code, listed = sheets("list")
    row = listed["sheets"][0]
    assert (row["title"], row["ticket"], row["ticket_key"], row["rev"]) == ("Trip", "t_abc123", "ORCH-7", 0)
    code, got = sheets("range", "travel-budget", "A1:A1")
    assert got["tab"] == "Budget"
    code, again = sheets("new", "travel-budget")
    assert code == 2 and again["code"] == "conflict"
    code, bad = sheets("new", "x", "--ticket", "ORCH-999")
    assert code == 2 and bad["code"] == "not_found"


def test_new_from_a_workspace_file_with_charts_registers_but_warns(ws, sheets):
    write_budget(ws / "docs" / "q1.xlsx", chart=True)
    code, out = sheets("new", "q1", "--from", "docs/q1.xlsx")
    assert code == 0, out
    assert out["revision"] == 0 and "charts" in out["note"] and "will not write" in out["note"]
    assert sheets("get", "q1", "Plan!B2")[1]["value"] == 420
    code, out = sheets("new", "out", "--from", "../elsewhere.xlsx")
    assert code == 2


def test_refusals_in_plain_words(budget, sheets):
    assert sheets("get", "nope", "A1")[1]["code"] == "not_found"
    assert sheets("get", "travel-budget", "A1:B2")[1]["code"] == "invalid"
    assert sheets("get", "travel-budget", "11A")[1]["code"] == "invalid"
    assert sheets("get", "travel-budget", "Nope!A1")[1]["code"] == "not_found"
    assert sheets("range", "travel-budget", "A1:ZZ1000")[1]["code"] == "too_large"
    code, out = sheets("set", "travel-budget", "A1", "--values", "{bad")
    assert code == 2 and "not JSON" in out["error"]


def test_a_file_open_in_another_program_is_refused_in_plain_words(budget, sheets, ws, monkeypatch, capsys):
    """Excel or OneDrive holding the xlsx makes the replace fail (PermissionError on Windows): a refusal, no traceback."""
    from orch_sheets import book
    from orch_sheets.cli import main

    def locked(data, path):
        raise PermissionError(13, "Access is denied", str(path))

    monkeypatch.setattr(book, "write_bytes", locked)
    code, out = sheets("set", "travel-budget", "Plan!B2", "5")
    assert code == 2 and out["code"] == "busy"
    assert out["error"] == "The file may be open in another program: close it and try again."
    assert main(["set", "travel-budget", "Plan!B2", "5"]) == 2
    err = capsys.readouterr().err
    assert err.startswith("Refused: The file may be open") and "Traceback" not in err


def test_a_linked_state_folder_is_refused_in_plain_words(budget, sheets, ws, tmp_path):
    """store._state refuses a .orch/addons link with a RuntimeError: the command line says it, no traceback."""
    addons = ws / ".orch" / "addons"
    if addons.exists():
        import shutil

        shutil.rmtree(addons)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    addons.symlink_to(elsewhere, target_is_directory=True)
    code, out = sheets("set", "travel-budget", "Plan!B2", "5")
    assert code == 2 and out["code"] == "refused"
    assert "is a symbolic link" in out["error"]


def test_history_and_cli_text(budget, sheets, ws, capsys):
    sheets("set", "travel-budget", "Plan!B2", "1")
    _code, out = sheets("history")
    assert out["changes"][0]["ref"] == "B2" and out["changes"][0]["by"] == "agent:claude"
    assert out["changes"][0]["who"]["kind"] == "helper"
    from orch_sheets.cli import main

    assert main(["get", "travel-budget", "Plan!B2"]) == 0
    assert "B2 = 1" in capsys.readouterr().out
    assert main(["get", "nope", "A1"]) == 2
    assert capsys.readouterr().err.startswith("Refused: There is no sheet called nope")


def test_two_processes_never_write_at_once(budget, ws):
    """The lock is a file lock: a second holder in another process waits (here: times out)."""
    import subprocess

    code = (
        "import sys, time; from pathlib import Path; from orch_sheets import store\n"
        "with store.writing(Path(sys.argv[1])):\n    print('in', flush=True); time.sleep(3)\n"
    )
    p = subprocess.Popen(
        [sys.executable, "-c", code, str(ws)], stdout=subprocess.PIPE, text=True, env=os.environ
    )
    assert p.stdout.readline().strip() == "in"
    with pytest.raises(TimeoutError), safety.write_lock(store._state(ws), timeout=0.3):
        pass
    p.wait(10)
    with store.writing(ws):
        pass


def test_the_page_writes_through_the_same_rules(budget, ws):
    """The page (ORCH-3172) writes through store.set_cell; it gets the same rules."""
    assert store.set_cell(ws, "travel-budget", 0, "B2", "7", "human:me")["changed"] is True
    with pytest.raises(store.Conflict):
        store.set_cell(ws, "travel-budget", 0, "B3", "7", "human:me", rev=0)
    write_budget(ws / "sheets" / "c.xlsx", chart=True)
    with pytest.raises(ValueError, match="charts") as refused:  # the page answers a ValueError with 400
        store.set_cell(ws, "c", 0, "B2", "1", "human:me")
    assert isinstance(refused.value, safety.Unsafe)
    assert json.loads((ws / ".orch/addons/sheets/sheets.json").read_text())["travel-budget"]["rev"] == 1


def test_hidden_first_tab_keeps_indexes_right(ws, sheets):
    import ironcalc

    m = ironcalc.create("x", "en", "UTC")
    m.new_sheet()
    m.set_user_input(0, 1, 1, "secret")
    m.set_user_input(1, 1, 1, "open")
    m.set_sheet_state(0, "hidden")
    (ws / "sheets").mkdir()
    m.save_to_xlsx(str(ws / "sheets" / "h.xlsx"))
    assert sheets("get", "h", "A1")[1]["value"] == "open"  # the first visible tab
    code, out = sheets("set", "h", "B1", "2")
    assert code == 0, out
    assert out["tab"] == "Sheet2"
    assert sheets("get", "h", "Sheet1!A1")[1]["value"] == "secret"


def test_one_file_is_one_sheet(budget, sheets):
    code, out = sheets("new", "alias", "--from", "sheets/travel-budget.xlsx")
    assert code == 2 and out["code"] == "conflict" and "travel-budget" in out["error"]


def test_openpyxl_comment_layout_and_unreadable_parts_are_refused(tmp_path):
    path = write_budget(tmp_path / "c.xlsx")
    with zipfile.ZipFile(path, "a") as z:
        z.writestr("xl/comments/comment1.xml", "<comments/>")
    assert safety.parts(path) == ["comments"]
    path = write_budget(tmp_path / "v.xlsx")
    with zipfile.ZipFile(path, "a") as z:  # a worksheet part under another name
        z.writestr("xl/worksheets/budget.xml", "<worksheet><dataValidations count='1'/></worksheet>")
    assert safety.parts(path) == ["dropdown lists (data validation)"]
    raw = bytearray(write_budget(tmp_path / "r.xlsx").read_bytes())
    i = raw.find(b"<sheetData")  # break a compressed sheet inside a zip that still opens
    if i > 0:
        raw[i : i + 10] = b"XXXXXXXXXX"
    assert safety.parts(bytes(raw)) in ([], [safety.UNREADABLE], [safety.NOT_XLSX])


def test_backups_keep_the_newest_ten(ws, monkeypatch):
    monkeypatch.setattr(safety.time, "strftime", lambda *a: "20261207-120000")
    made = [safety.backup(ws, "b", bytes([n])) for n in range(12)]
    left = sorted(p.name for p in (ws / safety.BACKUPS).iterdir())
    assert len(left) == 10
    assert (ws / made[-1]).read_bytes() == bytes([11])
    assert not (ws / made[0]).exists() and not (ws / made[1]).exists()


def test_a_file_changed_while_orch_works_is_never_overwritten(budget, sheets, ws, monkeypatch):
    from orch_sheets import book

    real = book.load_bytes

    def load_then_someone_saves(data, folder):
        model = real(data, folder)
        budget.write_bytes(budget.read_bytes() + b"")  # same bytes: still fine
        return model

    monkeypatch.setattr(book, "load_bytes", load_then_someone_saves)
    assert sheets("set", "travel-budget", "Plan!B2", "1")[0] == 0

    def load_then_excel_saves(data, folder):
        model = real(data, folder)
        write_budget(budget)  # Excel writes the file again meanwhile
        return model

    monkeypatch.setattr(book, "load_bytes", load_then_excel_saves)
    code, out = sheets("set", "travel-budget", "Plan!B3", "2")
    assert code == 2 and out["code"] == "conflict" and "Nothing was written" in out["error"]
    monkeypatch.setattr(book, "load_bytes", real)
    assert sheets("get", "travel-budget", "Plan!B3")[1]["value"] == 280  # Excel's file, untouched


def test_a_big_set_is_one_history_line(budget, sheets):
    """ORCH-3849: 600 cells are one line in the history, with their range."""
    values = json.dumps([[r * 10 + c for c in range(6)] for r in range(100)])
    code, out = sheets("set", "travel-budget", "Plan!H1:M100", "--values", values)
    assert code == 0, out
    _code, hist = sheets("history", "travel-budget")
    c = hist["changes"][0]
    assert (c["what"], c["ref"], c["count"]) == ("cells", "H1:M100", 600)
    assert c["text"] == "changed 600 cells in H1:M100"
    assert len([x for x in hist["changes"] if x.get("rev") == c["rev"]]) == 1
