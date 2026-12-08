"""Charts for sheets: bars by category and a line over time (ORCH-3171).

IronCalc has no charts, so the add-on keeps them itself: a small side file next to the sheet
(``sheets/<name>.charts.json``) holds what each chart shows (which cells, which kind), and this module draws it.
One layout (a list of plain shapes) feeds both pictures: SVG for the page and PNG for a ticket's proof.
The PNG carries the sheet's name, revision and time, so a person can see which state of the sheet it shows.

No orch import here: the CLI and the page call these functions with the values they read.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import re
import tempfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

KINDS = ("bar", "line")
SIDE_SUFFIX = ".charts.json"
SIDE_VERSION = 1
MAX_CHARTS = 20
MAX_POINTS = 200
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
CELL_RE = re.compile(r"^\$?([A-Za-z]{1,3})\$?([1-9][0-9]{0,6})$")

# Colours of the orch look (workspace/src/orch_ui/static/tokens.css). The SVG names the token first, so the page
# shows its own theme; the PNG and an SVG opened on its own use the value after it.
COLORS = {
    "bg": ("--surface", "#181b20"),
    "track": ("--surface-2", "#20242b"),
    "grid": ("--border", "#30363f"),
    "text": ("--text", "#edf0f3"),
    "muted": ("--text-muted", "#b2bac5"),
    "faint": ("--text-faint", "#a0aab6"),
    "brand": ("--brand", "#61d5b8"),
    "info": ("--info", "#8fbef5"),
    "warning": ("--warning", "#e5be72"),
    "success": ("--success", "#98cda3"),
}
BAR_COLORS = ("brand", "info", "warning", "success")


class ChartError(ValueError):
    """A chart that cannot be made, in plain words for the person (the CLI exits 2 with it)."""


# ---------------------------------------------------------------------------------------------------------------
# Cell ranges


def col_number(letters: str) -> int:
    n = 0
    for ch in letters.upper():
        n = n * 26 + (ord(ch) - 64)
    return n


def col_letters(n: int) -> str:
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


@dataclass(frozen=True)
class Range:
    tab: str | None  # sheet tab name, None = the first tab
    row1: int
    col1: int
    row2: int
    col2: int

    @property
    def cells(self) -> list[tuple[int, int]]:
        return [(r, c) for r in range(self.row1, self.row2 + 1) for c in range(self.col1, self.col2 + 1)]

    def __str__(self) -> str:
        a = f"{col_letters(self.col1)}{self.row1}"
        b = f"{col_letters(self.col2)}{self.row2}"
        ref = a if a == b else f"{a}:{b}"
        return f"{self.tab}!{ref}" if self.tab else ref


def parse_range(text: str, *, one_line: bool = True) -> Range:
    """``A2:A6``, ``Budget!I2:I6``, ``'My tab'!B3`` -> Range. ``one_line``: one row or one column only."""
    raw = (text or "").strip()
    tab = None
    if "!" in raw:
        tab, raw = raw.rsplit("!", 1)
        tab = tab.strip()
        if len(tab) >= 2 and tab[0] == tab[-1] == "'":
            tab = tab[1:-1].replace("''", "'")
        if not tab:
            raise ChartError(f"'{text}' has an empty sheet tab name before the '!'.")
    parts = raw.split(":")
    if len(parts) > 2:
        raise ChartError(f"'{text}' is not a cell range; write it like A2:A6.")
    m1 = CELL_RE.match(parts[0].strip())
    m2 = CELL_RE.match(parts[-1].strip())
    if not m1 or not m2:
        raise ChartError(f"'{text}' is not a cell range; write it like A2:A6.")
    r1, c1 = int(m1.group(2)), col_number(m1.group(1))
    r2, c2 = int(m2.group(2)), col_number(m2.group(1))
    rng = Range(tab, min(r1, r2), min(c1, c2), max(r1, r2), max(c1, c2))
    if one_line and rng.row1 != rng.row2 and rng.col1 != rng.col2:
        raise ChartError(f"'{text}' covers several rows and columns; give one column or one row.")
    size = (rng.row2 - rng.row1 + 1) * (rng.col2 - rng.col1 + 1)  # counted, never built, before the limit
    if size > MAX_POINTS:
        raise ChartError(f"'{text}' has {size} cells; a chart shows at most {MAX_POINTS}.")
    return rng


# Reads one cell: (tab or None, row, column) -> None, str, float or bool. The CLI passes one backed by the engine.
CellReader = Callable[[str | None, int, int], Any]


def model_reader(model: Any) -> CellReader:
    """A CellReader over an IronCalc model (``ironcalc.load_from_xlsx``), evaluated once."""
    model.evaluate()
    props = model.get_worksheets_properties()
    visible = [(i, p["name"]) for i, p in enumerate(props) if p.get("state", "visible") == "visible"]
    names = [n for _, n in visible]

    def read(tab: str | None, row: int, col: int) -> Any:
        if tab is None:
            index = visible[0][0] if visible else 0
        else:
            matches = [i for i, n in visible if n.lower() == tab.lower()]
            if not matches:
                raise ChartError(f"The sheet has no tab '{tab}'. Tabs: {', '.join(names)}.")
            index = matches[0]
        return model.get_cell_value(index, row, col)

    return read


def _number(value: Any) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) else None
    try:
        num = float(str(value).replace("'", "").replace(",", "").strip())
    except (ValueError, OverflowError):
        return None
    return num if math.isfinite(num) else None


def _label(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def read_series(spec: dict, read: CellReader) -> tuple[list[str], list[float], float | None]:
    """The chart's labels and numbers from the sheet, and the value of its reference line (when it has one).

    Rows whose label and number are both empty are left out (a range may run past the last filled row).
    A label with no number, or a number that is text, is refused: the chart would quietly show a wrong picture.
    """
    labels_rng = parse_range(spec["labels"])
    values_rng = parse_range(spec["values"])
    tab = spec.get("tab")
    lc = labels_rng.cells
    vc = values_rng.cells
    if len(lc) != len(vc):
        raise ChartError(
            f"The labels ({labels_rng}, {len(lc)} cells) and the numbers ({values_rng}, {len(vc)} cells) "
            "must have the same length."
        )
    labels: list[str] = []
    values: list[float] = []
    for (lr, lcol), (vr, vcol) in zip(lc, vc):
        label = _label(read(labels_rng.tab or tab, lr, lcol))
        raw = read(values_rng.tab or tab, vr, vcol)
        num = _number(raw)
        if not label and (raw is None or raw == ""):
            continue
        if num is None:
            where = f"{col_letters(vcol)}{vr}"
            raise ChartError(
                f"Cell {where} ('{_label(raw)}') is not a number; the chart needs a number there."
            )
        labels.append(label or f"{col_letters(lcol)}{lr}")
        values.append(num)
    if not values:
        raise ChartError(f"{labels_rng} and {values_rng} are empty; there is nothing to draw yet.")
    line_at = spec.get("line_at")
    ref_value = None
    if line_at is not None:
        if isinstance(line_at, (int, float)):
            ref_value = float(line_at)
        else:
            cell = parse_range(str(line_at))
            if len(cell.cells) != 1:
                raise ChartError(f"The reference line '{line_at}' must be one cell or one number.")
            r, c = cell.cells[0]
            ref_value = _number(read(cell.tab or tab, r, c))
            if ref_value is None:
                raise ChartError(f"Cell {line_at} is not a number; the reference line needs one.")
    return labels, values, ref_value


# ---------------------------------------------------------------------------------------------------------------
# The side file


def slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s[:40].rstrip("-") or "chart"


def side_path(sheet: Path | str) -> Path:
    """The side file next to the sheet's .xlsx: travel-budget.xlsx -> travel-budget.charts.json."""
    sheet = Path(sheet)
    return sheet.with_name(f"{sheet.stem}{SIDE_SUFFIX}")


def load_charts(sheet: Path | str) -> list[dict]:
    """The charts of a sheet, given the path of its .xlsx file."""
    path = side_path(sheet)
    name = Path(sheet).stem
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ChartError(
            f"The chart file of '{name}' cannot be read ({exc}); fix or delete {path.name}."
        ) from exc
    charts = data.get("charts") if isinstance(data, dict) else None
    if not isinstance(charts, list) or data.get("version") != SIDE_VERSION:
        raise ChartError(f"The chart file of '{name}' has no chart list; fix or delete {path.name}.")
    out = []
    for n, chart in enumerate(charts, 1):
        try:
            if not isinstance(chart, dict) or not isinstance(chart.get("id"), str):
                raise ChartError("it has no name")
            out.append(normalize(chart))
        except ChartError as exc:
            raise ChartError(
                f"Chart {n} in the chart file of '{name}' is broken ({exc}); fix or delete {path.name}."
            ) from exc
    return out


def get_chart(sheet: Path | str, chart_id: str) -> dict:
    charts = load_charts(sheet)
    for chart in charts:
        if chart["id"] == chart_id:
            return chart
    known = ", ".join(c["id"] for c in charts) or "none yet"
    raise ChartError(f"Sheet '{Path(sheet).stem}' has no chart '{chart_id}'. Charts: {known}.")


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def write_text_atomic(path: Path | str, text: str) -> None:
    _write_atomic(Path(path), text)


def _save(sheet: Path | str, charts: list[dict]) -> None:
    body = {"version": SIDE_VERSION, "sheet": Path(sheet).name, "charts": charts}
    _write_atomic(side_path(sheet), json.dumps(body, indent=2, ensure_ascii=False) + "\n")


def normalize(spec: dict) -> dict:
    """Check a chart's settings and return the stored form. Raises ChartError in plain words."""
    kind = spec.get("kind")
    if kind not in KINDS:
        raise ChartError(f"Chart kind must be bar (by category) or line (over time), not '{kind}'.")
    title = str(spec.get("title") or "").strip()
    if len(title) > 80:
        raise ChartError("The chart title is longer than 80 characters.")
    if not spec.get("labels") or not spec.get("values"):
        raise ChartError("A chart needs the labels (--labels A2:A6) and the numbers (--values I2:I6).")
    labels = str(parse_range(spec["labels"]))
    values = str(parse_range(spec["values"]))
    chart_id = spec.get("id") or slug(title or f"{kind}-{values}")
    if not ID_RE.match(chart_id):
        raise ChartError(f"Chart name '{chart_id}' may hold only a-z, 0-9 and '-' (at most 40).")
    out: dict[str, Any] = {"id": chart_id, "kind": kind, "title": title, "labels": labels, "values": values}
    if spec.get("tab"):
        out["tab"] = str(spec["tab"])
    if spec.get("cumulative"):
        if kind != "line":
            raise ChartError("A running total (--cumulative) is only for a line chart.")
        out["cumulative"] = True
    line_at = spec.get("line_at")
    if line_at not in (None, ""):
        num = _number(line_at)
        if num is not None and not CELL_RE.match(str(line_at).strip()):
            out["line_at"] = num
        else:
            out["line_at"] = str(parse_range(str(line_at)))
        out["line_label"] = str(spec.get("line_label") or "").strip()[:30]
    unit = str(spec.get("unit") or "").strip()
    if len(unit) > 8:
        raise ChartError("The unit (--unit) is longer than 8 characters.")
    if unit:
        out["unit"] = unit
    for key in ("by", "updated_at"):
        if spec.get(key):
            out[key] = str(spec[key])
    return out


@contextlib.contextmanager
def _locked(sheet: Path | str, lock_dir: Path | None = None):
    """One writer of a side file at a time, also across processes (the page and the commands).

    The lock file lives in ``lock_dir`` (the add-on's private state folder in the workspace, so the sheets folder
    gets no extra file), else next to the side file. Never in a shared temp folder: another user could hold it.
    """
    side = side_path(sheet)
    if lock_dir is not None:
        key = hashlib.sha256(str(side.resolve()).encode()).hexdigest()[:16]
        lock = Path(lock_dir) / f"charts-{key}.lock"
    else:
        lock = side.with_name(f".{Path(sheet).stem}.charts.lock")
    lock.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        if os.name == "nt":  # pragma: no cover - Windows
            import msvcrt

            os.lseek(fd, 0, 0)
            msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)  # closing lets the lock go


def save_chart(sheet: Path | str, spec: dict, *, lock_dir: Path | None = None) -> dict:
    """Add a chart, or replace the one with the same id. Returns the stored chart."""
    chart = normalize(spec)
    with _locked(sheet, lock_dir):
        return _save_one(sheet, chart)


def _save_one(sheet: Path | str, chart: dict) -> dict:
    charts = load_charts(sheet)
    for i, old in enumerate(charts):
        if old["id"] == chart["id"]:
            charts[i] = chart
            break
    else:
        if len(charts) >= MAX_CHARTS:
            raise ChartError(f"Sheet '{Path(sheet).stem}' has {MAX_CHARTS} charts already; remove one first.")
        charts.append(chart)
    _save(sheet, charts)
    return chart


def remove_chart(sheet: Path | str, chart_id: str, *, lock_dir: Path | None = None) -> bool:
    with _locked(sheet, lock_dir):
        return _remove_one(sheet, chart_id)


def _remove_one(sheet: Path | str, chart_id: str) -> bool:
    charts = load_charts(sheet)
    left = [c for c in charts if c["id"] != chart_id]
    if len(left) == len(charts):
        return False
    _save(sheet, left)
    return True


# ---------------------------------------------------------------------------------------------------------------
# Layout: plain shapes, drawn by both renderers


@dataclass
class Shape:
    kind: str  # rect, line, polyline, circle, text
    color: str  # a key of COLORS
    x: float = 0
    y: float = 0
    w: float = 0
    h: float = 0
    x2: float = 0
    y2: float = 0
    r: float = 0
    width: float = 1
    dash: bool = False
    points: list[tuple[float, float]] = field(default_factory=list)
    text: str = ""
    size: float = 12
    anchor: str = "start"  # start, middle, end
    bold: bool = False
    tip: str = ""


@dataclass
class Layout:
    width: int
    height: int
    title: str
    label: str  # what the chart says, for people who cannot see it (aria-label, alt text)
    shapes: list[Shape]


def fmt_number(v: float, unit: str = "") -> str:
    """1234.5 -> '1,235', 0.25 -> '0.25'; with the unit after it."""
    if abs(v) >= 100 or float(v).is_integer():
        text = f"{v:,.0f}"
    else:
        text = f"{v:,.2f}".rstrip("0").rstrip(".")
    return f"{text} {unit}".strip()


def short_number(v: float) -> str:
    a = abs(v)
    if a >= 1_000_000:
        s = f"{v / 1_000_000:.1f}".rstrip("0").rstrip(".") + "M"
    elif a >= 1_000:
        s = f"{v / 1_000:.1f}".rstrip("0").rstrip(".") + "k"
    else:
        s = fmt_number(v)
    return s


def nice_step(span: float, ticks: int = 4) -> float:
    if span <= 0:
        return 1.0
    raw = span / ticks
    mag = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 2.5, 5, 10):
        if raw <= m * mag:
            return m * mag
    return 10 * mag


def _clip(text: str, n: int) -> str:
    return text if len(text) <= n else text[: n - 1] + "…"


def layout_bar(
    title: str, labels: list[str], values: list[float], *, unit: str = "", width: int = 640
) -> Layout:
    """Horizontal bars, one row per category, largest scale = longest bar (the draft's look)."""
    top = 44 if title else 16
    row_h, gap = 22, 10
    height = top + len(values) * (row_h + gap) + 8
    label_w = min(170, 16 + 7 * max(len(_clip(lb, 22)) for lb in labels))
    num_w = 16 + 7 * max(len(fmt_number(v, unit)) for v in values)
    track_x = 16 + label_w
    track_w = max(60, width - track_x - num_w - 16)
    vmax = max(max(values), 0)
    vmin = min(min(values), 0)
    span = (vmax - vmin) or 1.0
    if not math.isfinite(span):
        raise ChartError("The numbers are too large to draw.")
    zero_x = track_x + (-vmin) / span * track_w
    shapes: list[Shape] = [Shape("rect", "bg", 0, 0, width, height)]
    if title:
        shapes.append(Shape("text", "text", 16, 26, text=_clip(title, 70), size=15, bold=True))
    for i, (lb, v) in enumerate(zip(labels, values)):
        y = top + i * (row_h + gap)
        shapes.append(Shape("text", "muted", 16, y + 15, text=_clip(lb, 22), size=12))
        shapes.append(Shape("rect", "track", track_x, y + 2, track_w, row_h - 4))
        bar_w = abs(v) / span * track_w
        bar_x = zero_x if v >= 0 else zero_x - bar_w
        if bar_w > 0:
            shapes.append(
                Shape(
                    "rect",
                    BAR_COLORS[i % len(BAR_COLORS)],
                    bar_x,
                    y + 2,
                    max(bar_w, 2),
                    row_h - 4,
                    tip=f"{lb}: {fmt_number(v, unit)}",
                )
            )
        shapes.append(
            Shape("text", "text", width - 16, y + 15, text=fmt_number(v, unit), size=12, anchor="end")
        )
    summary = ", ".join(f"{lb} {fmt_number(v, unit)}" for lb, v in zip(labels, values))
    label = f"{title or 'Bar chart'}: {summary}"
    return Layout(width, height, title, label, shapes)


def layout_line(
    title: str,
    labels: list[str],
    values: list[float],
    *,
    cumulative: bool = False,
    line_at: float | None = None,
    line_label: str = "",
    unit: str = "",
    width: int = 640,
    height: int = 300,
) -> Layout:
    """A line over time: one point per label, an optional running total and a dashed reference line (a budget)."""
    pts = list(values)
    if cumulative:
        run = 0.0
        pts = []
        for v in values:
            run += v
            pts.append(run)
    if not all(math.isfinite(v) for v in pts) or (line_at is not None and not math.isfinite(line_at)):
        raise ChartError("The numbers are too large to draw.")
    top = 44 if title else 16
    bottom = 28
    lo = min(min(pts), line_at if line_at is not None else 0.0, 0.0)
    hi = max(max(pts), line_at if line_at is not None else max(pts), 0.0)
    if hi == lo:
        hi = lo + 1
    if not math.isfinite(hi - lo):
        raise ChartError("The numbers are too large to draw.")
    step = nice_step(hi - lo)
    lo = math.floor(lo / step) * step
    hi = math.ceil(hi / step) * step
    left = 16 + 7 * max(len(short_number(lo)), len(short_number(hi))) + 8
    right = 20
    plot_w = width - left - right
    plot_h = height - top - bottom

    def x(i: int) -> float:
        return left + (plot_w / 2 if len(pts) == 1 else i * plot_w / (len(pts) - 1))

    def y(v: float) -> float:
        return top + plot_h - (v - lo) / (hi - lo) * plot_h

    shapes: list[Shape] = [Shape("rect", "bg", 0, 0, width, height)]
    if title:
        shapes.append(Shape("text", "text", 16, 26, text=_clip(title, 70), size=15, bold=True))
    g = lo
    while g <= hi + step / 1000:
        shapes.append(Shape("line", "grid", left, y(g), x2=width - right, y2=y(g)))
        shapes.append(Shape("text", "faint", left - 8, y(g) + 4, text=short_number(g), size=11, anchor="end"))
        g += step
    if line_at is not None:
        ly = y(line_at)
        shapes.append(Shape("line", "warning", left, ly, x2=width - right, y2=ly, width=1.5, dash=True))
        words = f"{line_label or 'Line'} {short_number(line_at)}"
        shapes.append(
            Shape("text", "warning", width - right - 2, ly - 6, text=_clip(words, 30), size=11, anchor="end")
        )
    coords = [(x(i), y(v)) for i, v in enumerate(pts)]
    if len(coords) > 1:
        shapes.append(Shape("polyline", "brand", width=2.5, points=coords))
    for (cx, cy), lb, v in zip(coords, labels, pts):
        shapes.append(Shape("circle", "brand", cx, cy, r=3, tip=f"{lb}: {fmt_number(v, unit)}"))
    # x labels: at most about 7, always the first and the last
    n = len(labels)
    every = max(1, math.ceil(n / 7))
    marks = sorted({*range(0, n, every), n - 1})
    for i in marks:
        anchor = "start" if i == 0 and n > 1 else "end" if i == n - 1 and n > 1 else "middle"
        shapes.append(
            Shape("text", "faint", x(i), height - 8, text=_clip(labels[i], 12), size=11, anchor=anchor)
        )
    last = fmt_number(pts[-1], unit)
    what = "running total" if cumulative else "last value"
    label = f"{title or 'Line chart'}: {n} points from {labels[0]} to {labels[-1]}, {what} {last}"
    if line_at is not None:
        label += f", {line_label or 'line'} at {fmt_number(line_at, unit)}"
    return Layout(width, height, title, label, shapes)


def layout_for(spec: dict, read: CellReader, *, width: int = 640) -> Layout:
    labels, values, ref = read_series(spec, read)
    if spec["kind"] == "bar":
        return layout_bar(spec.get("title", ""), labels, values, unit=spec.get("unit", ""), width=width)
    return layout_line(
        spec.get("title", ""),
        labels,
        values,
        cumulative=bool(spec.get("cumulative")),
        line_at=ref,
        line_label=spec.get("line_label", ""),
        unit=spec.get("unit", ""),
        width=width,
    )


# ---------------------------------------------------------------------------------------------------------------
# SVG


_NOT_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


def _xml(text: str, attr: bool = False) -> str:
    """Text for the SVG: characters XML forbids are dropped, markup is escaped."""
    clean = _NOT_XML.sub("", text)
    return escape(clean, {'"': "&quot;"}) if attr else escape(clean)


def _fill(key: str) -> str:
    var, hexv = COLORS[key]
    return f"var({var}, {hexv})"


def _f(v: float) -> str:
    return f"{v:.1f}".rstrip("0").rstrip(".")


def to_svg(lay: Layout) -> str:
    anchors = {"start": "start", "middle": "middle", "end": "end"}
    aria = _xml(lay.label, attr=True)
    head = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {lay.width} {lay.height}" '
        f'width="{lay.width}" height="{lay.height}" role="img" aria-label="{aria}" '
        f"font-family=\"ui-sans-serif, system-ui, -apple-system, 'Segoe UI', sans-serif\">"
    )
    out = [head, f"<title>{_xml(lay.label)}</title>"]
    for s in lay.shapes:
        tip = f"<title>{_xml(s.tip)}</title>" if s.tip else ""
        if s.kind == "rect":
            body = (
                f'<rect x="{_f(s.x)}" y="{_f(s.y)}" width="{_f(s.w)}" height="{_f(s.h)}" rx="3" '
                f'style="fill:{_fill(s.color)}"'
            )
            out.append(body + (f">{tip}</rect>" if tip else "/>"))
        elif s.kind == "line":
            dash = ";stroke-dasharray:5 4" if s.dash else ""
            out.append(
                f'<line x1="{_f(s.x)}" y1="{_f(s.y)}" x2="{_f(s.x2)}" y2="{_f(s.y2)}" '
                f'style="stroke:{_fill(s.color)};stroke-width:{_f(s.width)}{dash}"/>'
            )
        elif s.kind == "polyline":
            pts = " ".join(f"{_f(px)},{_f(py)}" for px, py in s.points)
            out.append(
                f'<polyline points="{pts}" style="fill:none;stroke:{_fill(s.color)};'
                f'stroke-width:{_f(s.width)};stroke-linejoin:round;stroke-linecap:round"/>'
            )
        elif s.kind == "circle":
            body = f'<circle cx="{_f(s.x)}" cy="{_f(s.y)}" r="{_f(s.r)}" style="fill:{_fill(s.color)}"'
            out.append(body + (f">{tip}</circle>" if tip else "/>"))
        elif s.kind == "text":
            weight = ' font-weight="600"' if s.bold else ""
            out.append(
                f'<text x="{_f(s.x)}" y="{_f(s.y)}" font-size="{_f(s.size)}" '
                f'text-anchor="{anchors[s.anchor]}"{weight} style="fill:{_fill(s.color)}">'
                f"{_xml(s.text)}</text>"
            )
    out.append("</svg>")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------------------------------------------------------
# PNG (the proof picture)


def proof_footer(sheet: str, revision: Any, when: datetime | None = None, fingerprint: str = "") -> str:
    when = when or datetime.now().astimezone()
    stamp = when.strftime("%Y-%m-%d %H:%M %Z").strip()
    if revision in (None, ""):
        rev = "revision unknown"
    elif str(revision).startswith("file "):  # no revision yet: the file's fingerprint
        rev = str(revision)
    else:
        rev = f"revision {revision}"
    if (
        fingerprint
    ):  # the file's own fingerprint: the picture names the exact file, also after an edit in Excel
        rev += f" · file {fingerprint}"
    return f"Sheet {sheet} · {rev} · {stamp}"


def _hex(key: str) -> tuple[int, int, int]:
    h = COLORS[key][1].lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


FONT_DIR = Path(__file__).with_name("fonts")


def _font(image_font: Any, px: float, bold: bool = False) -> Any:
    """The shipped DejaVu Sans (Latin-1 and more: ä ö ü ß é …), the same on macOS, Windows and Linux.

    Pillow's built-in font has only basic Latin and drew umlauts as empty boxes (ORCH-3469).
    """
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    try:
        return image_font.truetype(str(FONT_DIR / name), size=max(1, round(px)))
    except OSError:  # pragma: no cover - the font file is part of the add-on
        return image_font.load_default(size=px)


def to_png(lay: Layout, path: Path | str, *, footer: str = "", scale: int = 2) -> Path:
    """Draw the layout as a PNG (twice the size, sharp on a phone), with the proof line under the chart.

    Drawn at twice that size again and scaled down, so edges and lines are smooth (Pillow draws without it).
    """
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError as exc:  # pragma: no cover - Pillow is a dependency of the add-on
        raise ChartError("The picture needs Pillow; reinstall the sheets add-on.") from exc

    foot_h = 30 if footer else 0
    out_size = (lay.width * scale, (lay.height + foot_h) * scale)
    scale *= 2
    W, H = lay.width * scale, (lay.height + foot_h) * scale
    img = Image.new("RGB", (W, H), _hex("bg"))
    draw = ImageDraw.Draw(img)
    fonts: dict[float, Any] = {}

    def font(size: float, bold: bool = False) -> Any:
        key = (size, bold)
        if key not in fonts:
            fonts[key] = _font(ImageFont, size * scale, bold)
        return fonts[key]

    def S(v: float) -> float:
        return v * scale

    for s in lay.shapes:
        color = _hex(s.color)
        if s.kind == "rect":
            draw.rounded_rectangle([S(s.x), S(s.y), S(s.x + s.w), S(s.y + s.h)], radius=S(3), fill=color)
        elif s.kind == "line":
            if s.dash:
                length = math.hypot(s.x2 - s.x, s.y2 - s.y) or 1
                pos = 0.0
                while pos < length:
                    a = pos / length
                    b = min(pos + 5, length) / length
                    draw.line(
                        [
                            S(s.x + (s.x2 - s.x) * a),
                            S(s.y + (s.y2 - s.y) * a),
                            S(s.x + (s.x2 - s.x) * b),
                            S(s.y + (s.y2 - s.y) * b),
                        ],
                        fill=color,
                        width=max(1, round(S(s.width))),
                    )
                    pos += 9
            else:
                draw.line([S(s.x), S(s.y), S(s.x2), S(s.y2)], fill=color, width=max(1, round(S(s.width))))
        elif s.kind == "polyline":
            draw.line(
                [(S(px), S(py)) for px, py in s.points], fill=color, width=round(S(s.width)), joint="curve"
            )
        elif s.kind == "circle":
            draw.ellipse([S(s.x - s.r), S(s.y - s.r), S(s.x + s.r), S(s.y + s.r)], fill=color)
        elif s.kind == "text":
            f = font(s.size, s.bold)
            anchor = {"start": "ls", "middle": "ms", "end": "rs"}[s.anchor]
            draw.text((S(s.x), S(s.y)), s.text, fill=color, font=f, anchor=anchor)
    if footer:
        y0 = S(lay.height)
        draw.line([0, y0, W, y0], fill=_hex("grid"), width=max(1, scale))
        draw.text((S(16), y0 + S(20)), footer, fill=_hex("muted"), font=font(11), anchor="ls")
    img = img.resize(out_size, Image.Resampling.LANCZOS)
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{out.name}.", suffix=".png", dir=out.parent)
    os.close(fd)
    try:
        img.save(tmp, format="PNG", optimize=True)
        os.replace(tmp, out)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return out


# ---------------------------------------------------------------------------------------------------------------
# What the CLI and the page call


def describe(charts: Iterable[dict]) -> list[dict]:
    return [{k: c[k] for k in ("id", "kind", "title", "labels", "values") if k in c} for c in charts]


def list_charts(sheet: Path | str) -> list[dict]:
    return load_charts(sheet)


def render_svg(sheet: Path | str, chart_id: str, read: CellReader) -> str:
    return to_svg(layout_for(get_chart(sheet, chart_id), read))


def render_png(
    sheet: Path | str,
    chart_id: str,
    read: CellReader,
    path: Path | str,
    *,
    name: str | None = None,
    revision: Any = None,
    when: datetime | None = None,
) -> Path:
    """The proof picture; ``name`` is the sheet's id as people see it (default: the file name)."""
    lay = layout_for(get_chart(sheet, chart_id), read)
    return to_png(lay, path, footer=proof_footer(name or Path(sheet).stem, revision, when))
