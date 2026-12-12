"""``orch sheets chart``: add, list, draw and remove a sheet's charts (ORCH-3171).

    orch sheets chart travel-budget --json                       the sheet's charts
    orch sheets chart travel-budget --kind bar --title "Spend per category" --labels A2:A6 --values I2:I6 --json
    orch sheets chart travel-budget spend-over-time --kind line --labels A2:A14 --values B2:B14 \\
        --cumulative --line-at I10 --line-label Budget --json  add or change one (its name, or one from the title)
    orch sheets chart travel-budget spend-per-category --png proof.png --json   the chart picture for a ticket
    orch sheets chart travel-budget spend-per-category --svg chart.svg
    orch sheets chart travel-budget spend-per-category --remove --json

The chart picture carries the sheet's name, its revision and the time, so a ticket shows which state it proves.
"""

from __future__ import annotations

import argparse
import os
import shlex
from pathlib import Path
from typing import Any
from urllib.parse import quote

from . import book, safety, store
from . import chart as c


def add_parser(sub: Any) -> argparse.ArgumentParser:
    p = sub.add_parser(
        "chart", help="add, list, draw or remove a chart of a sheet (bars by category, line over time)"
    )
    p.add_argument("sheet", help="the sheet's name")
    p.add_argument("chart", nargs="?", help="the chart's name (default: made from --title)")
    p.add_argument(
        "--kind", choices=c.KINDS, help="bar = by category, line = over time; adds or changes the chart"
    )
    p.add_argument("--title")
    p.add_argument("--labels", help="the cells with the names or dates, e.g. A2:A6 or Budget!A2:A6")
    p.add_argument("--values", help="the cells with the numbers, e.g. I2:I6")
    p.add_argument("--tab", help="the sheet tab the cells are on (default: the first)")
    p.add_argument(
        "--cumulative",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="line: draw the running total (--no-cumulative: the plain values)",
    )
    p.add_argument(
        "--line-at",
        help="a dashed reference line on a line chart at a number or a cell (a budget); none removes it",
    )
    p.add_argument("--line-label", help="words on the reference line")
    p.add_argument("--unit", help="written after each number, e.g. CHF")
    p.add_argument("--png", help="write the chart picture (PNG) to this file")
    p.add_argument("--svg", help="write the chart as SVG to this file")
    p.add_argument("--remove", action="store_true", help="remove the chart")
    p.add_argument("--by", help="who changes it (a run card passes human:<who>)")
    p.add_argument("--json", action="store_true")
    return p


def find_sheet(root: Path, sid: str) -> tuple[Path, dict]:
    """The sheet's .xlsx and its store entry (id, title, rev, ticket). A name is found the way the other sheet
    commands find it (its id, or the id of a title: 'Travel Budget' -> travel-budget). Refused in plain words when
    unknown."""
    meta = store.get(root, sid if store.ID_RE.match(sid or "") else store.slug(sid or ""))
    path = store._inside(root, meta["path"]) if meta else None
    if meta is None or path is None:
        known = ", ".join(s["id"] for s in store.list_sheets(root)) or "none yet"
        raise c.ChartError(f"There is no sheet '{sid}' in this workspace. Sheets: {known}.")
    return path, meta


def reader(path: Path) -> c.CellReader:
    return c.model_reader(book.load(path))


def _record(root: Path, meta: dict, by: str | None, text: str, ref: str) -> None:
    store.record(
        root,
        {
            "sheet": meta["id"],
            "by": by or "helper",
            "ticket": meta.get("ticket_key") or meta.get("ticket"),
            "what": "chart",
            "ref": ref,
            "text": text,
            "rev": meta.get("rev", 0),
        },
    )


# What the page calls (ORCH-3172): the charts of a sheet and one as SVG.
def charts_of(root: Path, sid: str) -> list[dict]:
    path, _ = find_sheet(Path(root), sid)
    return c.describe(c.list_charts(path))


def page_charts(root: Path, sid: str) -> list[dict]:
    """The sheet view's charts: {id, title, src, alt}; the page loads src as a picture (GET /api/chart).

    A chart that cannot be drawn right now (a cell became text, a broken chart file) is left out, so the sheet
    itself always opens; `orch sheets chart <sheet> <chart> --svg` says why in plain words."""
    try:
        path, _ = find_sheet(Path(root), sid)
        charts = c.list_charts(path)
        if not charts:
            return []
        read = reader(path)
    except c.ChartError:
        return []
    out = []
    for chart in charts:
        try:
            lay = c.layout_for(chart, read)
        except c.ChartError:
            continue
        src = f"/api/chart?s={quote(sid, safe='')}&c={quote(chart['id'], safe='')}"
        out.append(
            {"id": chart["id"], "title": chart.get("title") or chart["id"], "src": src, "alt": lay.label}
        )
    return out


def svg_of(root: Path, sid: str, chart_id: str) -> str:
    path, _ = find_sheet(Path(root), sid)
    return c.render_svg(path, chart_id, reader(path))


def _out_path(text: str, keep: list[Path]) -> Path:
    """Where a picture goes; never onto the sheet, its chart file or their lock (a picture would replace them)."""
    path = Path(text).expanduser()
    path = path if path.is_absolute() else Path.cwd() / path
    target = path.resolve()
    for own in keep:
        same = target == own.resolve()
        if not same and target.exists() and own.exists():
            same = os.path.samefile(target, own)
        if same:
            raise c.ChartError(f"{text} is the sheet's own file; write the picture to another file.")
    return path


def _shown(path: Path) -> str:
    """The written file as the evidence command takes it: relative to here when it is inside, else in full."""
    try:
        return str(path.relative_to(Path.cwd()))
    except ValueError:
        return str(path)


def fingerprint(path: Path) -> str:
    """The start of the sheet's fingerprint as the commands keep it (safety.fingerprint), short for the picture."""
    return safety.fingerprint(path).removeprefix("sha256:")[:8]


def run(args: argparse.Namespace, root: Path) -> tuple[int, dict | str]:
    """Returns (exit code, answer). Raises c.ChartError for a refusal (exit 2, plain words)."""
    name = args.sheet
    path, meta = find_sheet(root, name)
    if args.by:  # stored on the chart and in the change list: the same check as every other sheet command
        from . import commands

        try:
            args.by = commands._actor(args.by)
        except commands.Refused as e:
            raise c.ChartError(str(e)) from None

    if args.remove:
        if not args.chart:
            raise c.ChartError("Say which chart to remove: orch sheets chart <sheet> <chart> --remove.")
        if not c.remove_chart(path, args.chart, lock_dir=store._state(root)):
            c.get_chart(path, args.chart)  # raises with the list of charts
        _record(root, meta, args.by, f"removed chart {args.chart}", args.chart)
        return 0, {"sheet": name, "removed": args.chart}

    changing = args.kind is not None
    edits = (args.title, args.labels, args.values, args.tab, args.line_at, args.line_label, args.unit)
    if not changing and (any(v is not None for v in edits) or args.cumulative is not None):
        raise c.ChartError("To add or change a chart, say its kind: --kind bar or --kind line.")
    if changing:
        old: dict = {}
        if args.chart:
            old = next((ch for ch in c.load_charts(path) if ch["id"] == args.chart), {})
        spec = {**old, "kind": args.kind, "id": args.chart or old.get("id")}
        for key in ("title", "labels", "values", "tab", "line_label", "unit"):
            value = getattr(args, key)
            if value is not None:
                spec[key] = value
        if args.line_at is not None:
            if args.line_at.strip().lower() in ("", "none"):
                spec.pop("line_at", None)
                spec.pop("line_label", None)
            else:
                spec["line_at"] = args.line_at
        if args.kind == "bar" and spec.get("line_at") not in (None, ""):
            raise c.ChartError(
                "A bar chart has no reference line; use --kind line for --line-at, or say --line-at none."
            )
        keep = bool(old.get("cumulative")) and args.kind == "line"
        spec["cumulative"] = keep if args.cumulative is None else args.cumulative
        if args.by:
            spec["by"] = args.by
        # draw it once before saving, so a chart that cannot be drawn is never stored
        c.layout_for(c.normalize(spec), reader(path))
        chart = c.save_chart(path, spec, lock_dir=store._state(root))
        chart_id = chart["id"]
        words = f'{"changed" if old else "added"} chart "{chart.get("title") or chart_id}"'
        _record(root, meta, args.by, words, chart_id)
    elif args.chart:
        chart = c.get_chart(path, args.chart)
        chart_id = chart["id"]
    else:
        charts = c.list_charts(path)
        if args.png or args.svg:
            raise c.ChartError("Say which chart to draw: orch sheets chart <sheet> <chart> --png <file>.")
        return 0, {"sheet": name, "charts": c.describe(charts)}

    answer: dict[str, Any] = {"sheet": name, "chart": chart_id, "kind": chart["kind"]}
    if args.png or args.svg:
        keep = [path, c.side_path(path)]
        svg_path = _out_path(args.svg, keep) if args.svg else None
        png_path = _out_path(args.png, keep) if args.png else None
        lay = c.layout_for(chart, reader(path))
        print_hash = fingerprint(path)
        answer["label"] = lay.label
        if svg_path:
            c.write_text_atomic(svg_path, c.to_svg(lay))  # replaces a link, never writes through it
            answer["svg"] = str(svg_path)
        if png_path:
            revision = meta.get("rev", 0)
            footer = c.proof_footer(name, revision, fingerprint=print_hash)
            png = c.to_png(lay, png_path, footer=footer)
            answer["png"] = str(png)
            answer["revision"] = revision
            answer["file"] = print_hash
            # quoted: the title and the file name come from people and are pasted into a shell
            title = shlex.quote(chart.get("title") or chart_id)
            answer["next"] = (
                f"orch check done <ticket> <step> --file {shlex.quote(_shown(png))} --title {title}"
            )
    return 0, answer


def human(answer: dict) -> str:
    if "charts" in answer:
        if not answer["charts"]:
            return f"Sheet {answer['sheet']} has no charts yet."
        return "\n".join(
            f"{ch['id']}  {ch['kind']}  {ch.get('title', '')}  {ch['labels']} / {ch['values']}"
            for ch in answer["charts"]
        )
    if "removed" in answer:
        return f"Removed chart {answer['removed']} from {answer['sheet']}."
    lines = [f"Chart {answer['chart']} ({answer['kind']}) on {answer['sheet']}."]
    if answer.get("svg"):
        lines.append(f"SVG: {answer['svg']}")
    if answer.get("png"):
        lines.append(f"Chart picture: {answer['png']} (revision {answer['revision']}, file {answer['file']})")
        lines.append(f"Next: {answer['next']}")
    return "\n".join(lines)
