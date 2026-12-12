"""One .xlsx workbook through IronCalc: read the cells of one sheet, set one cell, save atomically.

Kept small on purpose: the page (ORCH-3172) reads and writes through these functions only. The engine rules
(revisions, fingerprint, backups, refusing files with parts IronCalc would drop) live with the orch sheets
commands (ORCH-3170) and may grow this module."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

MAX_ROWS = 500  # the page shows at most this many rows and columns of one sheet
MAX_COLS = 52
LOCALE, TZ = "en", "UTC"


def _engine():
    try:
        import ironcalc
    except ImportError as e:  # pragma: no cover - the add-on depends on it
        raise RuntimeError(
            "The spreadsheet engine (ironcalc) is not installed; reinstall the Sheets add-on."
        ) from e
    return ironcalc


def col_name(n: int) -> str:
    """1 -> A, 27 -> AA."""
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def parse_ref(ref: str) -> tuple[int, int]:
    """'I2' -> (row 2, column 9). ValueError for anything else."""
    ref = ref.strip().upper()
    letters = "".join(ch for ch in ref if ch.isalpha())
    digits = ref[len(letters) :]
    if not letters or not digits.isdigit() or ref != letters + digits or len(letters) > 3:
        raise ValueError(f"{ref!r} is not a cell like B3")
    col = 0
    for ch in letters:
        col = col * 26 + ord(ch) - 64
    row = int(digits)
    if not (1 <= row <= 1_048_576 and 1 <= col <= 16_384):
        raise ValueError(f"{ref!r} is outside the sheet")
    return row, col


def create():
    return _engine().create("Sheet1", LOCALE, TZ)


class Unreadable(ValueError):
    """The engine could not open a file (not a zip, broken xml, a part it cannot parse). A ValueError, so the page
    answers it as a refusal in these words instead of dropping the connection (ORCH-3854)."""


def load(path: Path):
    """Load and recalculate: some writers (xlsxwriter, scripts) store 0 as the cached value of every formula.
    A file the engine cannot open is refused with Unreadable."""
    engine = _engine()
    try:
        model = engine.load_from_xlsx(str(path), LOCALE, TZ)
        model.evaluate()
    except BaseException as e:  # the engine's WorkbookError, or a Rust panic (a BaseException) on an odd file
        if isinstance(e, (KeyboardInterrupt, SystemExit, GeneratorExit, MemoryError)):
            raise
        raise Unreadable(
            "orch cannot open this file: it is not an Excel workbook orch can read "
            f"({str(e)[:160]}). Open it in Excel, save it as .xlsx and try again."
        ) from None
    return model


def load_bytes(data: bytes, folder: Path):
    """Load one snapshot of a file (the bytes already read and checked), through a private temp copy: the engine
    loads .xlsx only from a path, and the live file may change meanwhile."""
    fd, tmp = tempfile.mkstemp(prefix=".sheets-snap-", suffix=".xlsx", dir=str(folder))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        return load(Path(tmp))
    finally:
        os.unlink(tmp)


def write_bytes(data: bytes, path: Path) -> None:
    """Write a whole file in one step (temp file next to it, then replace)."""
    fd, tmp = tempfile.mkstemp(prefix=".sheets-", suffix=".xlsx", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def save(model, path: Path) -> None:
    """IronCalc refuses to overwrite: write a temp file next to it, then replace (one step on every system)."""
    fd, tmp = tempfile.mkstemp(prefix=".sheets-", suffix=".xlsx", dir=str(path.parent))
    os.close(fd)
    os.unlink(tmp)
    try:
        model.save_to_xlsx(tmp)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _visible(model) -> list[tuple[int, str]]:
    """(engine index, name) of each visible sheet. The engine counts hidden sheets too, so the page's tab
    position is mapped through this list."""
    props = model.get_worksheets_properties()
    return [(i, p["name"]) for i, p in enumerate(props) if p.get("state", "visible") == "visible"]


def all_tabs(model) -> list[str]:
    """Every tab by its engine index (hidden ones too)."""
    return [p["name"] for p in model.get_worksheets_properties()]


def resolve_tab(model, wanted: int | str | None) -> int:
    """-> the engine index of a tab. `wanted`: an int = the position among visible tabs (the page's tab), a name
    (any case), a 1-based number as text (all tabs), or None = the first visible tab. LookupError when none."""
    names = all_tabs(model)
    vis = _visible(model)
    if isinstance(wanted, int):
        if 0 <= wanted < len(vis):
            return vis[wanted][0]
    elif wanted is None or wanted == "":
        return vis[0][0] if vis else 0
    else:
        for i, n in enumerate(names):
            if n.lower() == wanted.lower():
                return i
        if wanted.isdigit() and 1 <= int(wanted) <= len(names):
            return int(wanted) - 1
    raise LookupError(f"This file has no tab {wanted}. Its tabs: {', '.join(names)}.")


def value(model, sheet: int, row: int, col: int):
    """The computed value of a cell (engine index) as JSON: a whole float becomes an int."""
    v = model.get_cell_value(sheet, row, col)
    if isinstance(v, float) and v.is_integer() and abs(v) < 2**53:
        return int(v)
    return v


def type_into(model, sheet: int, ref: str, text: str) -> str:
    """Type into one cell of a tab by engine index, without recalculating; returns what was typed there before.
    Empty text clears the cell."""
    row, col = parse_ref(ref)
    old = model.get_cell_content(sheet, row, col)
    if text == "":
        model.clear_cell_contents(sheet, row, col)
    else:
        model.set_user_input(sheet, row, col, text)
    return old


def tab_names(model) -> list[str]:
    return [name for _, name in _visible(model)]


def _index(model, tab: int) -> int:
    vis = _visible(model)
    if not 0 <= tab < len(vis):
        raise ValueError("That sheet is not in this file.")
    return vis[tab][0]


def _is_number(model, sheet: int, row: int, col: int) -> bool:
    try:
        return str(model.get_cell_type(sheet, row, col)).endswith("Number")
    except Exception:  # noqa: BLE001 - an odd cell is shown as text
        return False


def _bold(model, sheet: int, row: int, col: int) -> bool:
    try:
        font = (model.get_cell_style(sheet, row, col) or {}).get("font") or {}
    except Exception:  # noqa: BLE001 - a cell without a readable style is plain
        return False
    return bool(font.get("b"))


def read(model, sheet: int = 0) -> dict:
    """The cells of one sheet as rows of {v: shown value, f: what was typed (a formula or the value), n: number}.

    Empty cells are None. Rows and columns are cut at MAX_ROWS / MAX_COLS (`cut` says so)."""
    names = tab_names(model)
    tab, sheet = sheet, _index(model, sheet)
    filled = [(r, c) for s, r, c in model.get_all_cells() if s == sheet]
    rows = min(max((r for r, _ in filled), default=0), MAX_ROWS)
    cols = min(max((c for _, c in filled), default=0), MAX_COLS)
    grid: list[list[dict | None]] = [[None] * cols for _ in range(rows)]
    for r, c in filled:
        if r > rows or c > cols:
            continue
        typed = model.get_cell_content(sheet, r, c)
        shown = model.get_formatted_cell_value(sheet, r, c)
        if typed == "" and shown == "":
            continue
        cell = {"v": shown, "n": _is_number(model, sheet, r, c)}
        if typed != shown:
            cell["f"] = typed
        if _bold(model, sheet, r, c):
            cell["b"] = True
        grid[r - 1][c - 1] = cell
    all_rows = max((r for r, _ in filled), default=0)
    all_cols = max((c for _, c in filled), default=0)
    return {
        "tabs": names,
        "tab": tab,
        "cols": [col_name(c) for c in range(1, cols + 1)],
        "rows": grid,
        "cut": all_rows > rows or all_cols > cols,
    }


def cell_text(model, sheet: int, ref: str) -> str:
    row, col = parse_ref(ref)
    return model.get_cell_content(_index(model, sheet), row, col)


def set_cell(model, sheet: int, ref: str, text: str) -> tuple[str, str]:
    """Type `text` into one cell as a person would (a leading = is a formula), recalculate. Returns (old, new)
    as typed. Empty text clears the cell."""
    row, col = parse_ref(ref)
    sheet = _index(model, sheet)
    old = model.get_cell_content(sheet, row, col)
    if text == "":
        model.clear_cell_contents(sheet, row, col)
    else:
        model.set_user_input(sheet, row, col, text)
    model.evaluate()
    return old, model.get_cell_content(sheet, row, col)
