"""Bugs found by reading the Files add-on a second time (after ORCH-5014). Each test failed on develop."""

import io
import json
import zipfile

from orch_files import extract, index, preview

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
ODT = (
    'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
    'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"'
)


def zipped(parts: dict[str, str]) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for name, text in parts.items():
            z.writestr(name, text)
    return b.getvalue()


def word(body: str) -> bytes:
    return zipped({"word/document.xml": f'<w:document xmlns:w="{W}"><w:body>{body}</w:body></w:document>'})


def workspace(tmp_path, files: dict[str, str]):
    (tmp_path / ".orch").mkdir()
    for name, text in files.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    index.refresh(tmp_path)
    return tmp_path


def names(root, q: str) -> list[str]:
    return [i["name"] for i in index.search(root, q)["items"]]


# 1 ---- an OpenDocument text kept only its styled words
def test_an_opendocument_text_keeps_all_its_words():
    data = zipped(
        {
            "content.xml": f"<office:document-content {ODT}><office:body><office:text>"
            "<text:h>Budget plan</text:h>"
            "<text:p>We pay <text:span>4200</text:span> francs in March.</text:p>"
            "<text:p>A plain second paragraph.</text:p>"
            "</office:text></office:body></office:document-content>"
        }
    )
    assert extract.office_text(data, "odt").splitlines() == [
        "Budget plan",
        "We pay 4200 francs in March.",
        "A plain second paragraph.",
    ]


def test_an_opendocument_field_in_a_sentence_keeps_its_words():
    dc = 'xmlns:dc="http://purl.org/dc/elements/1.1/"'
    data = zipped(
        {
            "content.xml": f"<office:document-content {ODT} {dc}><office:body><office:text>"
            "<text:p>Due <text:date>1 May</text:date> at the <text:bookmark-ref>office</text:bookmark-ref>"
            "<office:annotation><dc:date>2026-01-01</dc:date></office:annotation>.</text:p>"
            "</office:text></office:body></office:document-content>"
        }
    )
    assert extract.office_text(data, "odt") == "Due 1 May at the office."


# 2 ---- names with ß, or with accents outside the Latin letters, were never found
def test_names_in_any_script_are_found_by_their_own_words(tmp_path):
    files = ["Straße.txt", "район.txt", "がっこう.txt", "한국어.txt", "Ελλάδα.txt", "Müller.txt"]
    root = workspace(tmp_path, dict.fromkeys(files, "x"))
    for q, name in (
        ("straße", "Straße.txt"),
        ("strasse", "Straße.txt"),
        ("район", "район.txt"),
        ("がっこう", "がっこう.txt"),
        ("한국어", "한국어.txt"),
        ("Ελλάδα", "Ελλάδα.txt"),
        ("ελλαδα", "Ελλάδα.txt"),
        ("muller", "Müller.txt"),
    ):
        assert names(root, q) == [name], q


def test_text_in_any_script_is_found_too(tmp_path):
    root = workspace(tmp_path, {"a.md": "Наш район растёт\n", "b.md": "Die Straße ist gesperrt\n"})
    assert names(root, "район") == ["a.md"]
    assert names(root, "straße") == ["b.md"]


# 3 ---- a Word paragraph that starts with a number showed a backslash before it
def test_word_text_gets_no_backslash_before_a_plain_number():
    assert preview._as_plain_md("2024 was a good year\n10 apples") == "2024 was a good year\n\n10 apples"
    # only what the note view would read as a heading or a list point is marked (the view drops the mark)
    assert preview._as_plain_md("# not a heading\n- not a point\n1. not a point\n#hash\n-5 degrees") == (
        "\\# not a heading\n\n\\- not a point\n\n1\\. not a point\n\n#hash\n\n-5 degrees"
    )


# 4 ---- a line break or a tab inside a Word paragraph glued two words into one
def test_a_line_break_or_tab_in_word_keeps_the_words_apart():
    data = word("<w:p><w:r><w:t>Name:</w:t><w:tab/><w:t>Anna</w:t><w:br/><w:t>Bern</w:t></w:r></w:p>")
    assert extract.office_text(data, "docx").split() == ["Name:", "Anna", "Bern"]


# 5 ---- the text of a text box was read twice, once glued to the paragraph around it
def test_a_text_box_in_word_is_read_once():
    data = word(
        "<w:p><w:r><w:t>Around</w:t></w:r><w:r><w:txbxContent>"
        "<w:p><w:r><w:t>In the box</w:t></w:r></w:p>"
        "</w:txbxContent></w:r></w:p>"
        "<w:p><w:r><w:t>After</w:t></w:r></w:p>"
    )
    assert extract.office_text(data, "docx").splitlines() == ["Around", "In the box", "After"]


def test_a_text_box_word_saved_twice_for_old_programs_is_read_once():
    """Word writes a drawn text box twice: for itself (Choice) and for old programs (Fallback)."""
    mc = "http://schemas.openxmlformats.org/markup-compatibility/2006"
    box = "<w:txbxContent><w:p><w:r><w:t>In the box</w:t></w:r></w:p></w:txbxContent>"
    data = word(
        f'<w:p><w:r><w:t>Around</w:t></w:r><w:r><mc:AlternateContent xmlns:mc="{mc}">'
        f"<mc:Choice>{box}</mc:Choice><mc:Fallback>{box}</mc:Fallback>"
        "</mc:AlternateContent></w:r></w:p>"
    )
    assert extract.office_text(data, "docx").splitlines() == ["Around", "In the box"]


# 6 ---- a short word on another line than the long one hid the file
def test_a_short_word_may_be_on_another_line_than_the_long_one(tmp_path):
    root = workspace(tmp_path, {"notes.md": "the invoice is paid\nwe meet at 9 pm\n"})
    got = index.search(root, "pm invoice")["items"]
    assert [i["name"] for i in got] == ["notes.md"]
    assert got[0]["line"] == "the invoice is paid"
    # the line shown is the one with the long word, not the first one that happens to hold the short one
    (root / "plan.md").write_text("we go to market tomorrow\nthe receipt is here\n", encoding="utf-8")
    index.refresh(root)
    got = index.search(root, "to receipt")["items"]
    assert [(i["name"], i["line"]) for i in got] == [("plan.md", "the receipt is here")]
    assert names(root, "zz receipt") == []  # every word must still be there


# 7 ---- one ticket file with a wrong shape stopped every index pass
def test_a_ticket_file_with_a_wrong_shape_does_not_stop_the_index(tmp_path):
    root = workspace(tmp_path, {"a.md": "hello there"})
    tickets = root / ".orch" / "tickets"
    tickets.mkdir()
    for n, doc in enumerate(({"checklist": 5}, {"checklist": [{"evidence": 7}]}, {"checklist": [7]})):
        (tickets / f"t_wrong{n}aa.json").write_text(json.dumps(doc), encoding="utf-8")
    (tickets / "t_good00aa.json").write_text(
        json.dumps({"key": "X-1", "title": "Good one"}), encoding="utf-8"
    )
    art = tickets / "t_good00aa" / "artifacts"
    art.mkdir(parents=True)
    (art / "result.md").write_text("done", encoding="utf-8")
    index.refresh(root)  # no error
    assert [g["tickets"][0]["title"] for g in index.ticket_groups(root)] == ["Good one"]
