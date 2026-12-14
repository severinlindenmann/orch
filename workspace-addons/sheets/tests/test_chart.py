"""Charts of the sheets add-on (ORCH-3171): bars by category, a line over time, the side file and the proof picture."""

from __future__ import annotations

import json
import re
import subprocess
import threading
import xml.etree.ElementTree as ET
from datetime import UTC, datetime

import pytest

from orch_sheets import chart as c

WHEN = datetime(2026, 12, 7, 20, 15, tzinfo=UTC)

# The travel budget of the approved draft: categories in A/B, 13 weeks in D/E, the budget in B20.
CELLS = {
    (1, 1): "Category",
    (1, 2): "CHF",
    (2, 1): "Lodging",
    (2, 2): 2950.0,
    (3, 1): "Food",
    (3, 2): 2050.0,
    (4, 1): "Transport",
    (4, 2): 1190.0,
    (5, 1): "Activities",
    (5, 2): 1416.0,
    (20, 1): "Budget",
    (20, 2): 8000.0,
    (1, 4): "Week",
    (1, 5): "Spend",
}
WEEKS = [480, 480, 480, 480, 610, 610, 610, 610, 720, 720, 580, 580, 560]
for _i, _v in enumerate(WEEKS, 2):
    CELLS[(_i, 4)] = f"W{_i - 1}"
    CELLS[(_i, 5)] = float(_v)

BAR = {"kind": "bar", "title": "Spend per category", "labels": "A2:A5", "values": "B2:B5", "unit": "CHF"}
LINE = {
    "kind": "line",
    "title": "Spend over time",
    "labels": "D2:D14",
    "values": "E2:E14",
    "cumulative": True,
    "line_at": "B20",
    "line_label": "Budget",
    "unit": "CHF",
}


def reader(cells=CELLS):
    def read(tab, row, col):
        return cells.get((row, col))

    return read


def svg_root(text: str) -> ET.Element:
    return ET.fromstring(text)


def ns(tag: str) -> str:
    return "{http://www.w3.org/2000/svg}" + tag


# ---------------------------------------------------------------- ranges


def test_parse_range_column_row_and_tab():
    r = c.parse_range("A2:A6")
    assert (r.row1, r.col1, r.row2, r.col2, r.tab) == (2, 1, 6, 1, None)
    assert str(c.parse_range("Budget!I6:I2")) == "Budget!I2:I6"
    assert c.parse_range("'My tab'!B3").tab == "My tab"
    assert str(c.parse_range("$AA$1:$AC$1")) == "AA1:AC1"


@pytest.mark.parametrize("bad", ["", "A0", "2A", "A1:B2", "A1:B2:C3", "!A1", "A1:A999"])
def test_parse_range_refuses_in_plain_words(bad):
    with pytest.raises(c.ChartError):
        c.parse_range(bad)


# ---------------------------------------------------------------- side file


def test_side_file_add_replace_remove(tmp_path):
    bar = c.save_chart(tmp_path / "travel-budget.xlsx", BAR)
    assert bar["id"] == "spend-per-category"
    c.save_chart(tmp_path / "travel-budget.xlsx", LINE)
    path = tmp_path / "travel-budget.charts.json"
    data = json.loads(path.read_text())
    assert data["version"] == 1 and data["sheet"] == "travel-budget.xlsx"
    assert [ch["id"] for ch in data["charts"]] == ["spend-per-category", "spend-over-time"]
    # the same id replaces, keeps the order
    c.save_chart(tmp_path / "travel-budget.xlsx", {**BAR, "values": "B2:B4"})
    assert [ch["values"] for ch in c.list_charts(tmp_path / "travel-budget.xlsx")] == ["B2:B4", "E2:E14"]
    assert c.remove_chart(tmp_path / "travel-budget.xlsx", "spend-per-category") is True
    assert c.remove_chart(tmp_path / "travel-budget.xlsx", "spend-per-category") is False
    assert [ch["id"] for ch in c.list_charts(tmp_path / "travel-budget.xlsx")] == ["spend-over-time"]
    left = [p.name for p in path.parent.glob(".*") if not p.name.endswith(".charts.lock")]
    assert not left, "no temp file left behind"


def test_side_file_missing_and_broken(tmp_path):
    assert c.list_charts(tmp_path / "none.xlsx") == []
    (tmp_path / "x.charts.json").write_text("{not json")
    with pytest.raises(c.ChartError, match="cannot be read"):
        c.list_charts(tmp_path / "x.xlsx")
    c.save_chart(tmp_path / "y.xlsx", BAR)
    with pytest.raises(c.ChartError, match="no chart 'nope'. Charts: spend-per-category"):
        c.get_chart(tmp_path / "y.xlsx", "nope")


@pytest.mark.parametrize(
    "spec, words",
    [
        ({**BAR, "kind": "pie"}, "bar .* or line"),
        ({**BAR, "labels": ""}, "needs the labels"),
        ({**BAR, "cumulative": True}, "only for a line"),
        ({**BAR, "id": "Not OK"}, "a-z, 0-9"),
        ({**BAR, "title": "x" * 81}, "80 characters"),
        ({**BAR, "unit": "dollars!!!"}, "8 characters"),
    ],
)
def test_normalize_refuses(spec, words):
    with pytest.raises(c.ChartError, match=words):
        c.normalize(spec)


def test_normalize_line_at_number_or_cell():
    assert c.normalize({**LINE, "line_at": "8000"})["line_at"] == 8000.0
    assert c.normalize({**LINE, "line_at": "b20"})["line_at"] == "B20"


# ---------------------------------------------------------------- reading the sheet


def test_read_series_skips_empty_rows_and_reads_line():
    labels, values, ref = c.read_series({**BAR, "labels": "A2:A9", "values": "B2:B9"}, reader())
    assert labels == ["Lodging", "Food", "Transport", "Activities"]
    assert values == [2950, 2050, 1190, 1416]
    assert ref is None
    _, _, ref = c.read_series(c.normalize(LINE), reader())
    assert ref == 8000


def test_read_series_refuses_text_in_a_number_cell():
    cells = dict(CELLS)
    cells[(3, 2)] = "lots"
    with pytest.raises(c.ChartError, match="B3 .*'lots'.* not a number"):
        c.read_series(BAR, reader(cells))


def test_read_series_refuses_different_lengths_and_empty():
    with pytest.raises(c.ChartError, match="same length"):
        c.read_series({**BAR, "values": "B2:B4"}, reader())
    with pytest.raises(c.ChartError, match="nothing to draw"):
        c.read_series({**BAR, "labels": "K2:K5", "values": "L2:L5"}, reader())


# ---------------------------------------------------------------- bars by category


def test_bar_chart_one_bar_per_category_scaled_to_the_largest():
    lay = c.layout_for(c.normalize(BAR), reader())
    bars = [s for s in lay.shapes if s.kind == "rect" and s.color in c.BAR_COLORS]
    assert [s.tip for s in bars] == [
        "Lodging: 2,950 CHF",
        "Food: 2,050 CHF",
        "Transport: 1,190 CHF",
        "Activities: 1,416 CHF",
    ]
    widths = [s.w for s in bars]
    assert widths[0] == max(widths)
    assert widths[1] / widths[0] == pytest.approx(2050 / 2950, rel=1e-3)
    assert "Spend per category: Lodging 2,950 CHF" in lay.label
    svg = svg_root(c.to_svg(lay))
    assert svg.get("role") == "img" and svg.get("aria-label") == lay.label
    assert len([r for r in svg.iter(ns("rect")) if r.find(ns("title")) is not None]) == 4
    assert [t.text for t in svg.iter(ns("text"))][:1] == ["Spend per category"]


def test_bar_chart_negative_values_start_at_zero():
    cells = {(1, 1): "In", (1, 2): 300.0, (2, 1): "Out", (2, 2): -100.0}
    lay = c.layout_for(c.normalize({"kind": "bar", "labels": "A1:A2", "values": "B1:B2"}), reader(cells))
    pos, neg = [s for s in lay.shapes if s.kind == "rect" and s.color in c.BAR_COLORS]
    assert neg.x + neg.w == pytest.approx(pos.x)  # the negative bar ends where the positive one starts


# ---------------------------------------------------------------- line over time


def test_line_chart_running_total_and_budget_line():
    lay = c.layout_for(c.normalize(LINE), reader())
    dots = [s for s in lay.shapes if s.kind == "circle"]
    assert len(dots) == 13
    assert dots[-1].tip == f"W13: {sum(WEEKS):,} CHF"
    ys = [d.y for d in dots]
    assert ys == sorted(ys, reverse=True), "a running total only goes up"
    xs = [d.x for d in dots]
    assert xs == sorted(xs)
    budget = [s for s in lay.shapes if s.kind == "line" and s.dash]
    assert len(budget) == 1 and budget[0].y < ys[-1], "the budget line sits above the last total"
    assert any(s.kind == "text" and s.text == "Budget 8k" for s in lay.shapes)
    assert f"running total {sum(WEEKS):,} CHF, Budget at 8,000 CHF" in lay.label
    svg = svg_root(c.to_svg(lay))
    assert len(list(svg.iter(ns("polyline")))) == 1
    assert len(list(svg.iter(ns("circle")))) == 13
    assert "stroke-dasharray" in ET.tostring(svg, encoding="unicode")


def test_line_chart_plain_values_and_one_point():
    lay = c.layout_for(c.normalize({**LINE, "cumulative": False, "line_at": None}), reader())
    dots = [s for s in lay.shapes if s.kind == "circle"]
    assert [d.tip.split(": ")[1] for d in dots][:2] == ["480 CHF", "480 CHF"]
    one = c.layout_line("One", ["W1"], [5.0])
    assert [s.kind for s in one.shapes].count("circle") == 1
    assert not [s for s in one.shapes if s.kind == "polyline"]


def test_line_chart_thins_x_labels_but_keeps_first_and_last():
    labels = [f"D{i}" for i in range(1, 41)]
    lay = c.layout_line("", labels, [float(i) for i in range(40)])
    xlab = [s.text for s in lay.shapes if s.kind == "text" and s.text.startswith("D")]
    assert xlab[0] == "D1" and xlab[-1] == "D40" and len(xlab) <= 8


def test_svg_escapes_sheet_text():
    cells = {(1, 1): '<b>&"x"', (1, 2): 1.0}
    lay = c.layout_for(
        c.normalize({"kind": "bar", "title": "A & B", "labels": "A1", "values": "B1"}), reader(cells)
    )
    text = c.to_svg(lay)
    svg_root(text)  # parses
    assert "<b>" not in text


# ---------------------------------------------------------------- the proof picture


def test_proof_footer_names_sheet_revision_and_time():
    assert (
        c.proof_footer("travel-budget", 7, WHEN) == "Sheet travel-budget · revision 7 · 2026-12-07 20:15 UTC"
    )
    assert "revision unknown" in c.proof_footer("x", None, WHEN)


@pytest.mark.parametrize("spec", [BAR, LINE], ids=["bar", "line"])
def test_png_proof_picture(tmp_path, spec):
    from PIL import Image

    c.save_chart(tmp_path / "travel-budget.xlsx", spec)
    chart_id = c.normalize(spec)["id"]
    out = c.render_png(
        tmp_path / "travel-budget.xlsx",
        chart_id,
        reader(),
        tmp_path / "out" / "proof.png",
        revision=7,
        when=WHEN,
    )
    assert out.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    lay = c.layout_for(c.get_chart(tmp_path / "travel-budget.xlsx", chart_id), reader())
    with Image.open(out) as img:
        assert img.size == (lay.width * 2, (lay.height + 30) * 2)  # chart + the proof line, twice as sharp
        colors = {rgb for _, rgb in img.convert("RGB").getcolors(1 << 20)}
        assert c._hex("brand") in colors  # the chart is drawn, not only the background
        # the proof line under the chart holds text
        foot = img.convert("RGB").crop((0, lay.height * 2 + 4, img.size[0], img.size[1]))
        assert len(foot.getcolors(1 << 20)) > 2
    assert not list(out.parent.glob(".*")), "no temp file left behind"


def test_png_differs_by_revision(tmp_path):
    c.save_chart(tmp_path / "b.xlsx", BAR)
    a = c.render_png(
        tmp_path / "b.xlsx", "spend-per-category", reader(), tmp_path / "a.png", revision=7, when=WHEN
    )
    b = c.render_png(
        tmp_path / "b.xlsx", "spend-per-category", reader(), tmp_path / "b.png", revision=8, when=WHEN
    )
    assert a.read_bytes() != b.read_bytes()


LATIN = "äöüÄÖÜßéèêàçñøåæœÉÈÇÑØÅ€–…·"
MISSING = ""  # a private-use character no font draws: it shows the font's empty box


@pytest.mark.parametrize("bold", [False, True], ids=["regular", "bold"])
def test_png_font_draws_umlauts_not_boxes(bold):
    # ORCH-3469: Pillow's built-in font drew 'Messe Müller & Söhne' as 'M□ller & S□hne'.
    from PIL import ImageFont

    font = c._font(ImageFont, 40, bold)
    assert isinstance(font, ImageFont.FreeTypeFont), "the shipped font is used, not Pillow's built-in one"
    box = bytes(font.getmask(MISSING))
    for ch in LATIN:
        assert bytes(font.getmask(ch)) != box, f"{ch!r} is drawn as an empty box"


def test_png_label_with_umlauts_is_drawn_with_letters(tmp_path):
    # The whole picture: a label with umlauts must look different from the same label with empty boxes.
    cells = dict(CELLS)

    def draw(label: str, name: str):
        cells[(2, 1)] = label
        return c.render_png(
            tmp_path / "b.xlsx", "spend-per-category", reader(cells), tmp_path / name, revision=7, when=WHEN
        ).read_bytes()

    c.save_chart(tmp_path / "b.xlsx", BAR)
    real = draw("Messe Müller & Söhne", "real.png")
    boxes = draw(f"Messe M{MISSING}ller & S{MISSING}hne", "boxes.png")
    assert real != boxes


# ---------------------------------------------------------------- a real .xlsx through the engine


def test_charts_from_a_real_xlsx(tmp_path):
    import ironcalc as ic

    model = ic.create("travel-budget", "en", "UTC")
    model.rename_sheet(0, "Budget")
    for (row, col), value in CELLS.items():
        model.set_user_input(0, row, col, str(value) if not isinstance(value, float) else repr(value))
    model.set_user_input(0, 20, 2, "=SUM(B2:B5)+394")  # the budget as a formula: 8,000
    model.evaluate()
    xlsx = tmp_path / "travel-budget.xlsx"
    model.save_to_xlsx(str(xlsx))
    read = c.model_reader(ic.load_from_xlsx(str(xlsx), "en", "UTC"))
    c.save_chart(tmp_path / "travel-budget.xlsx", BAR)
    c.save_chart(tmp_path / "travel-budget.xlsx", {**LINE, "tab": "Budget"})
    svg = c.render_svg(tmp_path / "travel-budget.xlsx", "spend-over-time", read)
    assert "Budget at 8,000 CHF" in svg_root(svg).get("aria-label")
    for chart_id in ("spend-per-category", "spend-over-time"):
        png = c.render_png(
            tmp_path / "travel-budget.xlsx", chart_id, read, tmp_path / f"{chart_id}.png", revision=3
        )
        assert png.stat().st_size > 2000
    with pytest.raises(c.ChartError, match="no tab 'Rates'"):
        c.render_svg(
            tmp_path / "travel-budget.xlsx", "spend-per-category", lambda tab, r, col: read("Rates", r, col)
        )


# ---------------------------------------------------------------- orch sheets chart (the command)


def _cmd(root, *argv):
    import argparse

    from orch_sheets import chart_cmd

    parser = argparse.ArgumentParser(prog="orch sheets")
    sub = parser.add_subparsers(dest="cmd")
    chart_cmd.add_parser(sub)
    return chart_cmd.run(parser.parse_args(["chart", *argv]), root)


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    import ironcalc as ic

    model = ic.create("travel-budget", "en", "UTC")
    for (row, col), value in CELLS.items():
        model.set_user_input(0, row, col, str(value))
    model.evaluate()
    (tmp_path / ".orch").mkdir()
    (tmp_path / "sheets").mkdir()
    model.save_to_xlsx(str(tmp_path / "sheets" / "travel-budget.xlsx"))
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_command_adds_both_kinds_and_draws_the_proof(workspace):
    code, out = _cmd(
        workspace,
        "travel-budget",
        "--kind",
        "bar",
        "--title",
        "Spend per category",
        "--labels",
        "A2:A5",
        "--values",
        "B2:B5",
        "--unit",
        "CHF",
        "--json",
    )
    assert code == 0 and out["chart"] == "spend-per-category" and out["kind"] == "bar"
    code, out = _cmd(
        workspace,
        "travel-budget",
        "spend-over-time",
        "--kind",
        "line",
        "--title",
        "Spend over time",
        "--labels",
        "D2:D14",
        "--values",
        "E2:E14",
        "--cumulative",
        "--line-at",
        "B20",
        "--line-label",
        "Budget",
        "--png",
        "out/proof.png",
        "--svg",
        "out/chart.svg",
        "--json",
    )
    assert out["chart"] == "spend-over-time"
    assert (workspace / "out" / "proof.png").read_bytes()[:4] == b"\x89PNG"
    assert out["png"] == str(workspace / "out" / "proof.png")
    assert out["revision"] == 0  # nobody changed a cell yet
    assert re.fullmatch(r"[0-9a-f]{8}", out["file"])  # the picture names the exact file
    assert out["next"].endswith("--file out/proof.png --title 'Spend over time'")
    assert "running total" in (workspace / "out" / "chart.svg").read_text()
    _, listing = _cmd(workspace, "travel-budget", "--json")
    assert [(ch["id"], ch["kind"]) for ch in listing["charts"]] == [
        ("spend-per-category", "bar"),
        ("spend-over-time", "line"),
    ]
    # change one setting, keep the rest
    _cmd(workspace, "travel-budget", "spend-over-time", "--kind", "line", "--title", "Spent so far")
    kept = c.get_chart(workspace / "sheets" / "travel-budget.xlsx", "spend-over-time")
    assert kept["title"] == "Spent so far" and kept["cumulative"] is True and kept["line_at"] == "B20"
    _, out = _cmd(workspace, "travel-budget", "spend-per-category", "--remove", "--json")
    assert out == {"sheet": "travel-budget", "removed": "spend-per-category"}


def test_command_uses_the_store_revision_and_records_the_change(workspace):
    from orch_sheets import store

    store.set_cell(workspace, "travel-budget", 0, "B2", "3000", by="agent:claude")
    _cmd(
        workspace,
        "travel-budget",
        "--kind",
        "bar",
        "--labels",
        "A2:A5",
        "--values",
        "B2:B5",
        "--title",
        "Bars",
    )
    _, out = _cmd(workspace, "travel-budget", "bars", "--png", "p.png", "--json")
    assert out["revision"] == 1
    assert "Lodging 3,000" in out["label"]  # drawn from the sheet as it is now
    newest = store.changes(workspace, "travel-budget")[0]
    assert (
        newest["what"] == "chart"
        and newest["text"] == 'added chart "Bars"'
        and newest["who"]["kind"] == "helper"
    )


def test_page_functions_and_the_real_command(workspace, capsys):
    from orch_sheets import chart_cmd, cli

    assert (
        cli.main(
            [
                "--dir",
                str(workspace),
                "chart",
                "travel-budget",
                "--kind",
                "line",
                "--title",
                "Weeks",
                "--labels",
                "D2:D14",
                "--values",
                "E2:E14",
                "--json",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["chart"] == "weeks"
    assert [ch["id"] for ch in chart_cmd.charts_of(workspace, "travel-budget")] == ["weeks"]
    assert chart_cmd.svg_of(workspace, "travel-budget", "weeks").startswith("<svg ")
    assert cli.main(["--dir", str(workspace), "chart", "travel-budget", "nope", "--png", "x.png"]) == 2
    assert capsys.readouterr().err.startswith("Refused: Sheet 'travel-budget' has no chart 'nope'")


@pytest.mark.parametrize(
    "argv, words",
    [
        (["nope", "--json"], "no sheet called nope. Sheets here: travel-budget"),
        (["travel-budget", "--title", "x"], "say its kind"),
        (["travel-budget", "--png", "x.png"], "which chart to draw"),
        (["travel-budget", "--remove"], "which chart to remove"),
        (["travel-budget", "ghost", "--remove"], "no chart 'ghost'"),
        (["travel-budget", "--kind", "bar", "--labels", "A2:A5", "--values", "A2:A5"], "A2 .* not a number"),
    ],
)
def test_command_refuses_in_plain_words(workspace, argv, words):
    with pytest.raises(c.ChartError, match=words):
        _cmd(workspace, *argv)
    assert not (workspace / "sheets" / "travel-budget.charts.json").exists(), (
        "a refused chart is never stored"
    )


def test_command_quotes_the_suggested_evidence_line(workspace):
    _cmd(
        workspace,
        "travel-budget",
        "q",
        "--kind",
        "bar",
        "--labels",
        "A2:A5",
        "--values",
        "B2:B5",
        "--title",
        'Spend "$(touch pwned)"',
    )
    _, out = _cmd(workspace, "travel-budget", "q", "--png", "a b.png")
    import shlex

    words = shlex.split(out["next"])
    assert words[-4:] == ["--file", "a b.png", "--title", 'Spend "$(touch pwned)"']


# ---------------------------------------------------------------- found by the outside review


def test_huge_range_is_refused_before_it_is_built():
    with pytest.raises(c.ChartError, match="9999999 cells"):
        c.parse_range("A1:A9999999")


@pytest.mark.parametrize("bad", ["NaN", "Infinity", "1e999", "-inf"])
def test_text_that_is_no_finite_number_is_refused(bad):
    cells = dict(CELLS)
    cells[(3, 2)] = bad
    with pytest.raises(c.ChartError, match="B3 .* not a number"):
        c.read_series(BAR, reader(cells))


def test_huge_numbers_are_refused_not_crashed():
    with pytest.raises(c.ChartError, match="too large"):
        c.layout_line("", ["a", "b"], [1e308, 1e308], cumulative=True)
    with pytest.raises(c.ChartError, match="too large"):
        c.layout_bar("", ["a", "b"], [1e308, -1e308])


def test_negative_reference_line_stays_inside_the_chart():
    lay = c.layout_line("", ["a", "b"], [5.0, 10.0], line_at=-100.0)
    (ref,) = [s for s in lay.shapes if s.kind == "line" and s.dash]
    assert 0 < ref.y < lay.height - 20


@pytest.mark.parametrize(
    "entry, words",
    [
        ({"id": "x"}, "Chart 1 .* is broken"),
        ({"id": 7, "kind": "bar", "labels": "A1", "values": "B1"}, "has no name"),
        ({"id": "x", "kind": "pie", "labels": "A1", "values": "B1"}, "bar .* or line"),
    ],
)
def test_broken_side_file_entries_are_refused_in_plain_words(tmp_path, entry, words):
    sheet = tmp_path / "s.xlsx"
    c.side_path(sheet).write_text(json.dumps({"version": 1, "charts": [entry]}))
    with pytest.raises(c.ChartError, match=words):
        c.list_charts(sheet)


def test_side_file_keeps_every_chart_when_written_at_once(tmp_path):
    sheet = tmp_path / "s.xlsx"
    errors = []

    def add(i):
        try:
            c.save_chart(sheet, {**BAR, "id": f"c{i}"})
        except Exception as exc:  # noqa: BLE001 - every failure is shown below
            errors.append(exc)

    threads = [threading.Thread(target=add, args=(i,)) for i in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert sorted(ch["id"] for ch in c.list_charts(sheet)) == sorted(f"c{i}" for i in range(12))


def test_svg_drops_characters_xml_forbids():
    cells = {(1, 1): "Lodging\x01\x0b", (1, 2): 1.0}
    lay = c.layout_for(c.normalize({"kind": "bar", "labels": "A1", "values": "B1"}), reader(cells))
    root = svg_root(c.to_svg(lay))
    assert "Lodging" in root.get("aria-label")


def test_command_never_writes_a_picture_onto_the_sheet(workspace):
    _cmd(workspace, "travel-budget", "b", "--kind", "bar", "--labels", "A2:A5", "--values", "B2:B5")
    before = (workspace / "sheets" / "travel-budget.xlsx").read_bytes()
    for target in ("sheets/travel-budget.xlsx", "sheets/travel-budget.charts.json"):
        for flag in ("--svg", "--png"):
            with pytest.raises(c.ChartError, match="the sheet's own file"):
                _cmd(workspace, "travel-budget", "b", flag, target)
    (workspace / "link.svg").symlink_to(workspace / "sheets" / "travel-budget.xlsx")
    with pytest.raises(c.ChartError, match="the sheet's own file"):
        _cmd(workspace, "travel-budget", "b", "--svg", "link.svg")
    assert (workspace / "sheets" / "travel-budget.xlsx").read_bytes() == before
    assert len(c.list_charts(workspace / "sheets" / "travel-budget.xlsx")) == 1


@pytest.mark.parametrize("flag", ["--unit", "--tab", "--line-label"])
def test_command_refuses_an_edit_without_a_kind(workspace, flag):
    with pytest.raises(c.ChartError, match="say its kind"):
        _cmd(workspace, "travel-budget", "x", flag, "y")
    with pytest.raises(c.ChartError, match="say its kind"):
        _cmd(workspace, "travel-budget", "x", "--cumulative")


def test_command_turns_running_total_and_reference_line_off(workspace):
    sheet = workspace / "sheets" / "travel-budget.xlsx"
    args = ["--labels", "D2:D14", "--values", "E2:E14", "--cumulative", "--line-at", "B20"]
    _cmd(workspace, "travel-budget", "w", "--kind", "line", *args, "--line-label", "Budget")
    _cmd(workspace, "travel-budget", "w", "--kind", "line", "--no-cumulative", "--line-at", "none")
    chart = c.get_chart(sheet, "w")
    assert not chart.get("cumulative")
    assert "line_at" not in chart and "line_label" not in chart


def test_suggested_evidence_line_names_the_written_file(workspace, tmp_path_factory):
    _cmd(workspace, "travel-budget", "b", "--kind", "bar", "--labels", "A2:A5", "--values", "B2:B5")
    elsewhere = tmp_path_factory.mktemp("elsewhere") / "proof.png"
    _, out = _cmd(workspace, "travel-budget", "b", "--png", str(elsewhere))
    assert shlex_words(out["next"])[-3] == str(elsewhere) == out["png"]
    _, out = _cmd(workspace, "travel-budget", "b", "--png", "./out/../p.png")
    assert (workspace / "p.png").exists()


def shlex_words(line):
    import shlex

    return shlex.split(line)


def test_suggested_evidence_line_is_safe_in_a_real_shell(workspace):
    sentinel = workspace / "pwned"  # the commands run in the workspace
    title = 'S "$(touch pwned)" `touch pwned` $HOME'
    _cmd(
        workspace,
        "travel-budget",
        "q",
        "--kind",
        "bar",
        "--labels",
        "A2:A5",
        "--values",
        "B2:B5",
        "--title",
        title,
    )
    _, out = _cmd(workspace, "travel-budget", "q", "--png", "a b.png")
    line = out["next"].replace("orch check done <ticket> <step>", "printf '%s\\n'", 1)
    done = subprocess.run(["/bin/sh", "-c", line], capture_output=True, text=True, check=True)
    assert done.stdout.splitlines() == ["--file", "a b.png", "--title", title]
    assert not sentinel.exists()


def test_command_keeps_its_lock_in_the_private_state_folder(workspace):
    _cmd(workspace, "travel-budget", "b", "--kind", "bar", "--labels", "A2:A5", "--values", "B2:B5")
    assert list((workspace / ".orch" / "addons" / "sheets").glob("charts-*.lock"))
    assert not [p for p in (workspace / "sheets").iterdir() if p.name.startswith(".")]


def test_lock_never_follows_a_link(tmp_path):
    sheet = tmp_path / "s.xlsx"
    target = tmp_path / "elsewhere"
    target.write_text("keep")
    (tmp_path / ".s.charts.lock").symlink_to(target)
    with pytest.raises(OSError):
        c.save_chart(sheet, BAR)
    assert target.read_text() == "keep"


def test_bar_chart_refuses_line_at_instead_of_dropping_it(workspace):
    """ORCH-3529: a bar chart draws no reference line, so --line-at says so and nothing is stored."""
    args = ["travel-budget", "--kind", "bar", "--labels", "A2:A5", "--values", "B2:B5", "--json"]
    with pytest.raises(c.ChartError, match="bar chart has no reference line"):
        _cmd(workspace, *args, "--line-at", "400", "--line-label", "Budget")
    assert c.load_charts(workspace / "sheets" / "travel-budget.xlsx") == []
    code, out = _cmd(workspace, *args, "--line-at", "none")  # dropping it is fine
    assert code == 0 and out["kind"] == "bar"


def test_command_finds_a_sheet_by_its_title_like_range_does(workspace):
    """ORCH-3854: orch sheets chart 'Travel Budget' said there was no sheet, while orch sheets range found it."""
    code, out = _cmd(
        workspace, "Travel Budget", "--kind", "bar", "--labels", "A2:A5", "--values", "B2:B5", "--json"
    )
    assert code == 0 and out["kind"] == "bar"


@pytest.mark.parametrize("by", ["somebody else", "human:", "agent:x;rm -rf"])
def test_command_refuses_a_wrong_by(workspace, by):
    """ORCH-3854: --by was stored on the chart and in the change list unchecked; the other commands check it."""
    with pytest.raises(c.ChartError, match="not a valid name"):
        _cmd(
            workspace, "travel-budget", "--kind", "bar", "--labels", "A2:A5", "--values", "B2:B5", "--by", by
        )
    _cmd(
        workspace,
        "travel-budget",
        "--kind",
        "bar",
        "--labels",
        "A2:A5",
        "--values",
        "B2:B5",
        "--by",
        "human:mara",
    )
