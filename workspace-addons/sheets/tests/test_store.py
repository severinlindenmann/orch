import json

import pytest

from orch_sheets import book, store

SID = "travel-budget"


def test_lists_the_sheets_folder(ws):
    (ws / "sheets" / "~$travel-budget.xlsx").write_bytes(b"lock file of Excel")
    (ws / "sheets" / "notes.txt").write_text("not a sheet")
    sheets = store.list_sheets(ws)
    assert [s["id"] for s in sheets] == [SID]
    assert sheets[0]["title"] == "Travel budget"
    assert sheets[0]["rev"] == 0 and sheets[0]["shared"] is False


def test_reads_values_formulas_and_bold(ws):
    d = store.read_sheet(ws, SID)
    assert d["tabs"] == ["Budget", "Rates"]
    assert d["cols"][0] == "A" and d["cols"][-1] == "I"
    head, colombia, total = d["rows"][0], d["rows"][1], d["rows"][6]
    assert head[0] == {"v": "Country", "n": False, "b": True}
    assert colombia[4] == {"v": "840,000", "n": True, "f": "840000"}
    assert colombia[8]["f"] == "=ROUND(SUM(E2:H2)*B2/D2,0)" and colombia[8]["v"] == "1,787"
    assert total[0]["b"] and total[8]["v"] == "7,606"
    assert d["rows"][6][2] is None
    assert store.read_sheet(ws, SID, 1)["rows"][0][0]["v"] == "Currency"


def test_typing_saves_recalculates_and_records(ws):
    res = store.set_cell(ws, SID, 0, "e3", "820", by="human:dashboard", rev=0)
    assert res == {"rev": 1, "changed": True}
    d = store.read_sheet(ws, SID)
    assert d["rows"][2][4]["v"] == "820"
    assert d["rows"][2][8]["v"] == "2,288"  # Peru's total follows
    assert d["rows"][6][8]["v"] == "7,652"  # and the grand total
    assert d["rev"] == 1
    [c] = store.changes(ws, SID)
    assert (c["ref"], c["old"], c["new"], c["rev"]) == ("E3", "770", "820", 1)
    assert c["who"] == {"kind": "you", "name": "You"}
    assert store.set_cell(ws, SID, 0, "E3", "820", by="human:dashboard", rev=1) == {
        "rev": 1,
        "changed": False,
    }


def test_a_formula_and_clearing_a_cell(ws):
    store.set_cell(ws, SID, 0, "A11", "Flights", by="agent:claude")
    store.set_cell(ws, SID, 0, "I11", "=I9-500", by="agent:claude")
    d = store.read_sheet(ws, SID)
    assert d["rows"][10][0]["v"] == "Flights" and d["rows"][10][8]["v"] == "-106"
    store.set_cell(ws, SID, 0, "A11", "", by="agent:claude")
    assert store.read_sheet(ws, SID)["rows"][10][0] is None
    assert store.changes(ws, SID)[0]["who"]["kind"] == "helper"


def test_an_old_revision_is_refused(ws):
    store.set_cell(ws, SID, 0, "E3", "820", by="agent:claude", rev=0)
    with pytest.raises(store.Conflict):
        store.set_cell(ws, SID, 0, "E3", "900", by="human:dashboard", rev=0)
    assert store.read_sheet(ws, SID)["rows"][2][4]["v"] == "820"


@pytest.mark.parametrize("ref", ["", "3E", "E", "AAAA1", "E0", "E3;rm"])
def test_a_wrong_cell_is_refused(ws, ref):
    with pytest.raises(ValueError):
        store.set_cell(ws, SID, 0, ref, "1", by="human:dashboard")


def test_a_wrong_sheet_tab_is_refused(ws):
    with pytest.raises(ValueError):
        store.set_cell(ws, SID, 5, "A1", "1", by="human:dashboard")
    with pytest.raises(ValueError):
        store.read_sheet(ws, SID, 7)


def test_registered_paths_stay_inside_the_workspace(ws, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside") / "x.xlsx"
    outside.write_bytes((ws / "sheets" / "travel-budget.xlsx").read_bytes())
    reg = {
        "evil": {"path": str(outside)},
        "up": {"path": "../x.xlsx"},
        "Bad Id": {"path": "sheets/travel-budget.xlsx"},
    }
    (ws / ".orch" / "addons" / "sheets").mkdir(parents=True)
    (ws / ".orch" / "addons" / "sheets" / "sheets.json").write_text(json.dumps(reg))
    assert [s["id"] for s in store.list_sheets(ws)] == [SID]
    assert store.get(ws, "evil") is None


def test_new_sheet_numbers_itself(ws):
    a = store.new_sheet(ws)
    b = store.new_sheet(ws)
    assert (a["title"], b["title"]) == ("Sheet 1", "Sheet 2")
    assert (ws / "sheets" / "sheet-1.xlsx").is_file()
    assert store.read_sheet(ws, "sheet-1")["rows"] == []
    with pytest.raises(ValueError):
        store.new_sheet(ws, "Sheet 1")


def test_overview_counts(ws):
    store.set_cell(ws, SID, 0, "E3", "820", by="agent:claude")
    store.set_cell(ws, SID, 0, "E4", "1200", by="link:Mara")
    o = store.overview(ws)
    assert (o["count"], o["shared"], o["changes_today"], o["changes_today_helper"]) == (1, 0, 2, 1)
    assert (
        o["recent"][0]["who"] == {"kind": "link", "name": "Mara"}
        and o["recent"][0]["title"] == "Travel budget"
    )


def test_link_ticket_sets_the_ticket_row(ws):
    calls = []

    def fake(root, *args, by="agent:sheets"):
        calls.append(args)
        if args[:2] == ("ticket", "show"):
            return {
                "id": "t_abc123",
                "key": "DM1-14",
                "title": "Plan 3 months",
                "ext": {"sheets": {"sheets": ["old"]}},
            }
        return {}

    res = store.link_ticket(ws, SID, "DM1-14", call=fake)
    assert res == {"sheet": SID, "ticket": "t_abc123", "key": "DM1-14"}
    ext = json.loads(calls[1][4])
    assert calls[1][:4] == ("ext", "set", "t_abc123", "sheets")
    assert ext == {"sheet": f"sheet/{SID}", "sheets": ["old", SID]}
    s = store.get(ws, SID)
    assert (s["ticket_key"], s["ticket_title"]) == ("DM1-14", "Plan 3 months")


def test_col_names():
    assert [book.col_name(n) for n in (1, 26, 27, 52, 703)] == ["A", "Z", "AA", "AZ", "AAA"]
    assert book.parse_ref("aa10") == (10, 27)


def test_hidden_first_sheet_does_not_shift_the_tabs(tmp_path):
    m = book.create()
    m.rename_sheet(0, "Secret")
    m.new_sheet()
    m.rename_sheet(1, "Shown")
    m.set_user_input(0, 1, 1, "hidden")
    m.set_user_input(1, 1, 1, "visible")
    m.set_sheet_state(0, "hidden")
    d = book.read(m, 0)
    assert d["tabs"] == ["Shown"] and d["rows"][0][0]["v"] == "visible"
    book.set_cell(m, 0, "A2", "typed")
    assert m.get_cell_content(1, 2, 1) == "typed" and m.get_cell_content(0, 2, 1) == ""
    with pytest.raises(ValueError):
        book.read(m, 1)


def test_refuses_a_linked_state_folder(ws, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    state = ws / ".orch" / "addons" / "sheets"
    state.parent.mkdir(parents=True, exist_ok=True)
    if state.exists():
        import shutil

        shutil.rmtree(state)
    state.symlink_to(elsewhere)
    with pytest.raises(RuntimeError):
        store.record(ws, {"sheet": SID, "what": "cell"})
    assert not any(elsewhere.iterdir())


def test_names_with_umlauts_or_other_letters_each_keep_their_own_sheet(ws):
    """ORCH-3847: 'Müller' and 'Mäller', 'Бюджет' and '预算' each have an id; no file vanishes from the list."""
    folder = ws / store.FOLDER
    folder.mkdir(exist_ok=True)
    names = ["Müller", "Mäller", "Bюджет", "Бюджет", "预算", "Straße", "Muller"]
    for name in names:
        book.write_bytes(bytes(book.create().to_xlsx()), folder / f"{name}.xlsx")
    paths = {f"{store.FOLDER}/{n}.xlsx" for n in names}
    sheets = [s for s in store.list_sheets(ws) if s["path"] in paths]
    ids = [s["id"] for s in sheets]
    assert len(ids) == len(set(ids)) == len(names)
    assert all(store.ID_RE.match(i) for i in ids)
    assert store.slug("Müller") == "muller" and store.slug("Straße") == "strasse"
    assert store.slug("Бюджет") != store.slug("预算") and store.slug("Бюджет").startswith("sheet-")
    for s in sheets:
        assert store.get(ws, s["id"])["path"] == s["path"]  # each one can be read
    assert store.new_sheet(ws, title="预算 2027")["id"] not in ids  # another non-Latin title is no clash


def test_link_ticket_waits_for_a_write_of_another_process(ws):
    """ORCH-3854: link_ticket took only this process's lock; a page save in the server process at the same time
    lost its revision and fingerprint. Now it waits for the lock across processes."""
    import threading

    from orch_sheets import safety

    def fake(root, *args, by="agent:sheets"):
        if args[:2] == ("ticket", "show"):
            return {"id": "t_abc123", "key": "DM1-14", "title": "Plan", "ext": {}}
        return {}

    store.get(ws, SID)  # registered
    held, release, done = threading.Event(), threading.Event(), threading.Event()

    def other_process():
        with safety.write_lock(store._state(ws)):
            held.set()
            release.wait(10)

    t = threading.Thread(target=other_process)
    t.start()
    assert held.wait(5)
    linker = threading.Thread(target=lambda: (store.link_ticket(ws, SID, "DM1-14", call=fake), done.set()))
    linker.start()
    try:
        assert not done.wait(0.6), "link_ticket wrote while another process held the sheets lock"
    finally:
        release.set()
        t.join(10)
    linker.join(10)
    assert done.is_set() and store.get(ws, SID)["ticket_key"] == "DM1-14"


@pytest.mark.parametrize("broken", [b"{not json", b"[1, 2]", b"{}" + b" " * (4 * 1024 * 1024)])
def test_a_broken_sheet_list_is_refused_not_written_over(ws, broken):
    """ORCH-3854: a broken or too large sheets.json was read as empty, and the next write kept only its own sheet
    (a shared sheet then took local writes). Writes are refused now; reading still lists the files."""
    f = store._state(ws) / "sheets.json"
    f.write_bytes(broken)
    with pytest.raises(store.Unreadable, match="nothing was changed"):
        store.set_cell(ws, SID, 0, "E3", "1", by="human:t")
    with pytest.raises(store.Unreadable):
        store.new_sheet(ws, title="Another")
    assert f.read_bytes() == broken
    assert [s["id"] for s in store.list_sheets(ws)] == [SID]


def test_a_missing_sheet_list_is_still_fine(ws):
    assert not (ws / store.STATE / "sheets.json").exists()
    store.set_cell(ws, SID, 0, "E3", "1", by="human:t")
    assert store.get(ws, SID)["rev"] >= 1


def test_link_ticket_with_a_broken_list_changes_no_ticket(ws):
    calls = []
    (store._state(ws) / "sheets.json").write_bytes(b"{broken")
    with pytest.raises(store.Unreadable):
        store.link_ticket(ws, SID, "DM1-14", call=lambda root, *a, by=None: calls.append(a) or {})
    assert calls == []


def test_a_big_write_is_one_log_line_in_one_write(ws, monkeypatch):
    """ORCH-3849: a set of many cells logged one line (and one open) per cell held the write lock for long."""
    opened = []
    real = store.runfiles.open_append
    monkeypatch.setattr(store.runfiles, "open_append", lambda p: opened.append(p) or real(p))
    cells = {f"{book.col_name(c)}{r}": str(r * c) for r in range(20, 40) for c in range(1, 11)}
    out = store.set_cells(ws, SID, 0, cells, by="agent:claude")
    assert len(out["changed"]) == 200 and len(opened) == 1
    [c] = store.changes(ws, SID)
    assert (c["what"], c["ref"], c["count"], c["rev"]) == ("cells", "A20:J39", 200, 1)
    assert c["text"] == "changed 200 cells in A20:J39" and c["who"]["kind"] == "helper"
    assert "cells" not in c  # past BULK_LOG only the range is kept
    # a few cells are one line too (ORCH-3872), each cell's old and new text kept
    opened.clear()
    store.set_cells(ws, SID, 0, {"A20": "x", "B20": "y"}, by="agent:claude")
    assert len(opened) == 1
    [c, _] = store.changes(ws, SID)
    assert (c["what"], c["ref"], c["count"], c["text"]) == ("cells", "A20:B20", 2, "changed A20 and B20")
    assert c["cells"] == [{"ref": "A20", "old": "20", "new": "x"}, {"ref": "B20", "old": "40", "new": "y"}]


def test_one_set_of_several_cells_is_one_line_in_the_page_and_history(ws, capsys):
    """ORCH-3872: orch sheets set A1:C1 wrote three lines; it is one line now, and one cell stays one line."""
    store.set_cells(ws, SID, 0, {"K1": "a", "L1": "b", "M1": "c", "N1": "d", "O1": "e"}, by="agent:claude")
    store.set_cells(ws, SID, 0, {"K2": "only"}, by="human:mara")
    store.set_cells(
        ws, SID, 0, {"K1": "a", "L3": "z"}, by="agent:claude"
    )  # K1 is unchanged: one cell changed
    lines = store.changes(ws, SID)
    assert [(c["what"], c["ref"]) for c in lines] == [("cell", "L3"), ("cell", "K2"), ("cells", "K1:O1")]
    assert lines[2]["text"] == "changed 5 cells in K1:O1" and lines[2]["count"] == 5
    assert [x["new"] for x in lines[2]["cells"]] == ["a", "b", "c", "d", "e"]
    long = "x" * (store.LOG_TEXT + 10)
    store.set_cells(ws, SID, 0, {"K5": long, "L5": "y"}, by="agent:claude")
    assert store.changes(ws, SID)[0]["cells"][0]["new"] == long[: store.LOG_TEXT] + "…"


def test_the_log_is_read_from_its_end_and_kept_small(ws, monkeypatch):
    """ORCH-3849: every poll read the whole log and the log never shrank."""
    state = ws / store.STATE
    state.mkdir(parents=True)
    log = state / "changes.jsonl"
    line = json.dumps({"at": 1, "sheet": SID, "by": "agent:claude", "what": "cell", "ref": "A1", "new": "x"})
    log.write_text((line + "\n") * 100_000, encoding="utf-8")  # an old, very long log
    read = []
    real = store._tail
    monkeypatch.setattr(store, "_tail", lambda p, limit: read.append(limit) or real(p, limit))
    store.record(ws, {"sheet": SID, "by": "agent:claude", "what": "new", "text": "newest"})
    assert len(store._all_changes(ws)) == store.KEEP_CHANGES
    assert store.overview(ws)["recent"][0]["text"] == "newest"
    assert read and max(read) <= store.LOG_BYTES // 2 + store.TAIL_BYTES
    # past LOG_BYTES the next write cuts the log back to its newest lines
    monkeypatch.setattr(store, "LOG_BYTES", 200_000)
    store.record(ws, {"sheet": SID, "by": "agent:claude", "what": "new", "text": "no lock, no cut"})
    assert log.stat().st_size > 200_000  # a writer without the lock never cuts (it could lose another's line)
    with store.writing(ws):
        store.record(ws, {"sheet": SID, "by": "agent:claude", "what": "new", "text": "after the cut"})
    assert log.stat().st_size <= 100_000
    lines = log.read_text(encoding="utf-8").splitlines()
    assert json.loads(lines[-1])["text"] == "after the cut" and json.loads(lines[-3])["text"] == "newest"
    assert all(json.loads(x) for x in lines)  # no half line at the start
    assert not [p for p in state.iterdir() if p.name.startswith(".tmp-")]


def test_a_long_typed_text_is_kept_short_in_the_log(ws):
    store.set_cell(ws, SID, 0, "A20", "x" * 5000, by="agent:claude")
    [c] = store.changes(ws, SID)
    assert c["new"] == "x" * store.LOG_TEXT + "…"
    assert store.read_sheet(ws, SID)["rows"][19][0]["v"] == "x" * 5000


def test_a_line_break_inside_a_typed_text_keeps_its_entry(ws):
    store.set_cell(ws, SID, 0, "A20", "one\u2028two\u0085three", by="agent:claude")
    [c] = store.changes(ws, SID)
    assert c["new"] == "one\u2028two\u0085three"


def test_the_tail_keeps_a_line_that_starts_right_at_the_cut(tmp_path):
    log = tmp_path / "changes.jsonl"
    log.write_bytes(b"aaaa\nbbbb\ncccc\n")
    assert store._tail(log, 10) == ["bbbb", "cccc"]  # bbbb starts exactly 10 bytes from the end
    assert store._tail(log, 9) == ["cccc"]  # a cut line is dropped
    assert store._tail(log, 100) == ["aaaa", "bbbb", "cccc"]


def test_files_the_page_does_not_show_are_named_with_why(ws):
    """ORCH-3872: an .xls, a .csv, a link and a registered sheet whose file is gone were left out without a word."""
    folder = ws / "sheets"
    (folder / "Budget 2025.xls").write_bytes(b"old excel")
    (folder / "bank.csv").write_text("a,b\n")
    (folder / "notes.txt").write_text("not a sheet")  # not a spreadsheet: no one expects it on the page
    (folder / "~$travel-budget.xlsx").write_bytes(b"Excel's lock file")
    (folder / ".hidden.xls").write_bytes(b"x")
    (folder / "elsewhere.xlsx").symlink_to(folder / "travel-budget.xlsx")
    state = ws / ".orch" / "addons" / "sheets"
    state.mkdir(parents=True, exist_ok=True)
    (state / "sheets.json").write_text(json.dumps({"gone": {"path": "sheets/gone.xlsx"}}), encoding="utf-8")
    left = store.skipped(ws)
    assert left == [
        {"path": "sheets/bank.csv", "why": "only .xlsx files open here: save as .xlsx in Excel"},
        {"path": "sheets/Budget 2025.xls", "why": "only .xlsx files open here: save as .xlsx in Excel"},
        {
            "path": "sheets/elsewhere.xlsx",
            "why": "a link to a file elsewhere: put the file itself in the sheets folder",
        },
        {"path": "sheets/gone.xlsx", "why": "the file is gone"},
    ]
    assert store.overview(ws)["skipped"] == left
    assert [s["id"] for s in store.list_sheets(ws)] == [SID]


def test_nothing_skipped_means_an_empty_list(ws):
    assert store.skipped(ws) == [] and store.overview(ws)["skipped"] == []


def test_orch_sheets_list_names_the_skipped_files(ws, capsys, monkeypatch):
    from orch_sheets.cli import main

    (ws / "sheets" / "old.xls").write_bytes(b"x")
    assert main(["--dir", str(ws), "list"]) == 0
    out = capsys.readouterr().out
    assert "Not shown (1): sheets/old.xls: only .xlsx files open here: save as .xlsx in Excel" in out
    assert main(["--dir", str(ws), "list", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["skipped"] == [
        {"path": "sheets/old.xls", "why": "only .xlsx files open here: save as .xlsx in Excel"}
    ]
