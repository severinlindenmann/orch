"""Bugs found by reading the Files add-on (ORCH-5014): each test failed on develop before its fix."""

import io
import zipfile
from pathlib import Path

from conftest import write

from orch_files import cli, extract, index, walk


def _broken_docx() -> bytes:
    """A Word file whose list of parts is fine but whose text part is damaged (a half-synced or cut download)."""
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", "<a>" + "hello world " * 200 + "</a>")
    data = bytearray(b.getvalue())
    for i in range(45, 60):  # inside the compressed bytes of the one part
        data[i] ^= 0xFF
    return bytes(data)


def test_a_damaged_office_file_does_not_stop_the_index(ws, capsys):
    """Its text could not be inflated, the error left refresh, and every later pass died on the same file: the
    text of all older files was never read and `orch files index` ended in a traceback."""
    write(ws, "Sales/broken.docx", _broken_docx())  # the newest file: read first
    write(ws, "older.md", "# Older\nfindme-older\n", 1_600_000_000)
    assert extract.office_text(_broken_docx(), "docx") == ""
    pr = index.refresh(ws)
    assert pr.unread == 0
    assert [i["path"] for i in index.search(ws, "findme-older")["items"]] == ["older.md"]
    assert [i["path"] for i in index.search(ws, "broken")["items"]] == ["Sales/broken.docx"]  # by name
    assert cli.main(["--dir", str(ws), "index"]) == 0


def test_a_sheet_cell_with_a_digit_python_cannot_read_does_not_end_the_read():
    """`"²".isdigit()` is true and `int("²")` raises: one such shared-string number ended the read."""
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("xl/sharedStrings.xml", f'<sst xmlns="{ns}"><si><t>Rent</t></si></sst>')
        z.writestr(
            "xl/worksheets/sheet1.xml",
            f'<worksheet xmlns="{ns}"><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c>'
            '<c r="B1" t="s"><v>²</v></c></row></sheetData></worksheet>',
        )
    assert extract.xlsx_rows(b.getvalue())[0] == [["Rent", "²"]]  # shown as written, not looked up


def test_a_gitignore_range_python_refuses_does_not_stop_the_walk(ws):
    """`[z-a]` is a range git reads as "matches nothing"; here it raised and no file was listed at all."""
    write(ws, ".gitignore", "[z-a].txt\n*.log\n")
    paths = {e.path for e in walk.walk(str(ws))}
    assert "notes.md" in paths and "debug.log" not in paths  # the other rules of the file still hold
    assert walk.Ignore("", ["[z-a].txt"]).match("z.txt", False) is None


def test_a_short_word_finds_names_with_accents(ws):
    """One or two letters search names only, but the folded word was compared with the unfolded name."""
    write(ws, "Über uns.txt", "hallo\n")
    write(ws, "Café.md", "menu\n")
    index.refresh(ws)
    assert [i["name"] for i in index.search(ws, "übe")["items"]] == ["Über uns.txt"]  # three letters did
    assert [i["name"] for i in index.search(ws, "üb")["items"]] == ["Über uns.txt"]
    assert [i["name"] for i in index.search(ws, "ub")["items"]] == ["Über uns.txt"]
    assert "Café.md" in [i["name"] for i in index.search(ws, "fé")["items"]]
    assert index.search(ws, "pr")["items"]  # plain names still match
    assert index.search(ws, "100%")["items"] == [] and index.search(ws, "_")["items"] == []


def test_a_name_that_ends_in_v_and_a_number_is_not_a_version():
    """nov2.md showed as "No" and stacked with nov1.md as two versions of one file."""
    assert index.nice_title("nov2.md") == "Nov2"
    assert index.nice_title("mov1.mp4") == "Mov1"
    assert index.version_of("nov2.md") is None and index.version_of("rev3.pdf") is None
    assert index.version_of("catalogue-draft-v2.pdf") == ("catalogue-draft.pdf", 2)
    assert index.version_of("Price list version 3.md") == ("price list.md", 3)
    assert index.version_of("offer.v12.docx") == ("offer.docx", 12)
    page = (Path(index.__file__).parent / "web" / "files.js").read_text(encoding="utf-8")
    assert (
        "[-_ .]v(?:ersion)?" in page and "[-_ .]?v(?:ersion)?" not in page
    )  # the page stacks by the same rule
