"""``orch sheets chart``: add, list, draw and remove a sheet's charts (ORCH-3171).

    orch sheets chart travel-budget --json                       the sheet's charts
    orch sheets chart travel-budget --kind bar --title "Spend per category" --labels A2:A6 --values I2:I6 --json
    orch sheets chart travel-budget spend-over-time --kind line --labels A2:A14 --values B2:B14 \\
        --cumulative --line-at I10 --line-label Budget --json  add or change one (its name, or one from the title)
    orch sheets chart travel-budget spend-per-category --png proof.png --json   the proof picture for a ticket
    orch sheets chart travel-budget spend-per-category --svg chart.svg
    orch sheets chart travel-budget spend-per-category --remove --json

The proof picture carries the sheet's name, its revision and the time, so a ticket shows which state it proves.
"""

from __future__ import annotations

import argparse
import hashlib
import shlex
from pathlib import Path
from typing import Any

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
    p.add_argument("--cumulative", action="store_true", help="line: draw the running total")
    p.add_argument("--line-at", help="a dashed reference line at a number or a cell (a budget)")
    p.add_argument("--line-label", help="words on the reference line")
    p.add_argument("--unit", help="written after each number, e.g. CHF")
    p.add_argument("--png", help="write the proof picture (PNG) to this file")
    p.add_argument("--svg", help="write the chart as SVG to this file")
    p.add_argument("--remove", action="store_true", help="remove the chart")
    p.add_argument("--by", help="who changes it (a run card passes human:<who>)")
    p.add_argument("--json", action="store_true")
    return p


def sheet_file(root: Path, name: str) -> Path:
    return root / "sheets" / f"{name}.xlsx"


def load_model(path: Path) -> Any:
    import ironcalc

    return ironcalc.load_from_xlsx(str(path), "en", "UTC")


def sheet_revision(root: Path, name: str, path: Path) -> str:
    """The sheet's revision from the store (ticket B); a short fingerprint of the file when the store has none."""
    try:
        from . import store

        rev = getattr(store, "revision", None)
        if rev is not None:
            value = rev(root, name)
            if value not in (None, ""):
                return str(value)
    except ImportError:
        pass
    return "file " + hashlib.sha256(path.read_bytes()).hexdigest()[:8]


def _out_path(text: str) -> Path:
    path = Path(text).expanduser()
    return path if path.is_absolute() else Path.cwd() / path


def run(args: argparse.Namespace, root: Path) -> tuple[int, dict | str]:
    """Returns (exit code, answer). Raises c.ChartError for a refusal (exit 2, plain words)."""
    name = args.sheet
    path = sheet_file(root, name)
    if not path.exists():
        raise c.ChartError(f"There is no sheet '{name}' in this workspace (orch sheets list shows them).")

    if args.remove:
        if not args.chart:
            raise c.ChartError("Say which chart to remove: orch sheets chart <sheet> <chart> --remove.")
        if not c.remove_chart(root, name, args.chart):
            c.get_chart(root, name, args.chart)  # raises with the list of charts
        return 0, {"sheet": name, "removed": args.chart}

    changing = args.kind is not None
    if not changing and any(v is not None for v in (args.title, args.labels, args.values, args.line_at)):
        raise c.ChartError("To add or change a chart, say its kind: --kind bar or --kind line.")
    if changing:
        old: dict = {}
        if args.chart:
            old = next((ch for ch in c.load_charts(root, name) if ch["id"] == args.chart), {})
        spec = {**old, "kind": args.kind, "id": args.chart or old.get("id")}
        for key in ("title", "labels", "values", "tab", "line_label", "unit"):
            value = getattr(args, key)
            if value is not None:
                spec[key] = value
        if args.line_at is not None:
            spec["line_at"] = args.line_at
        spec["cumulative"] = bool(args.cumulative) or (bool(old.get("cumulative")) and args.kind == "line")
        if args.by:
            spec["by"] = args.by
        # draw it once before saving, so a chart that cannot be drawn is never stored
        read = c.model_reader(load_model(path))
        c.layout_for(c.normalize(spec), read)
        chart = c.save_chart(root, name, spec)
        chart_id = chart["id"]
    elif args.chart:
        chart = c.get_chart(root, name, args.chart)
        chart_id = chart["id"]
    else:
        charts = c.list_charts(root, name)
        if args.png or args.svg:
            raise c.ChartError("Say which chart to draw: orch sheets chart <sheet> <chart> --png <file>.")
        return 0, {"sheet": name, "charts": c.describe(charts)}

    answer: dict[str, Any] = {"sheet": name, "chart": chart_id, "kind": chart["kind"]}
    if args.png or args.svg:
        read = c.model_reader(load_model(path))
        lay = c.layout_for(chart, read)
        answer["label"] = lay.label
        if args.svg:
            svg_path = _out_path(args.svg)
            svg_path.parent.mkdir(parents=True, exist_ok=True)
            svg_path.write_text(c.to_svg(lay), encoding="utf-8")
            answer["svg"] = str(svg_path)
        if args.png:
            revision = sheet_revision(root, name, path)
            png = c.to_png(lay, _out_path(args.png), footer=c.proof_footer(name, revision))
            answer["png"] = str(png)
            answer["revision"] = revision
            # quoted: the title and the file name come from people and are pasted into a shell
            title = shlex.quote(chart.get("title") or chart_id)
            answer["next"] = f"orch check done <ticket> <step> --file {shlex.quote(args.png)} --title {title}"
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
        lines.append(f"Proof picture: {answer['png']} (revision {answer['revision']})")
        lines.append(f"Next: {answer['next']}")
    return "\n".join(lines)
