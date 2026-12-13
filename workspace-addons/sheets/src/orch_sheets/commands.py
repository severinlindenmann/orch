"""orch sheets list|new|get|set|range|history (ORCH-3170) and share|unshare|pull, --remote (ORCH-3173).

Every command takes --json; exit 0 ok (one JSON value on stdout), 2 refused ({"error", "code"} with --json, else
"Refused: ..." on stderr), 1 bug. Writes go through store.set_cells (one revision per command, lock, fingerprint,
backup, refusal of files with parts orch would lose)."""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

from . import book, orchcli, safety, share, store

BIG_SHEET = 200_000  # filled cells: a local sheet above this still works but is slow (ORCH-3169)
MAX_RANGE = 100_000  # cells one range/set may cover


class Refused(Exception):
    def __init__(self, message: str, code: str = "refused"):
        super().__init__(message)
        self.code = code


# ---------- small helpers ----------


def _sid(root: Path, name: str) -> dict:
    sid = store.slug(name) if not store.ID_RE.match(name or "") else name
    meta = store.get(root, sid)
    if meta is None:
        raise Refused(f"There is no sheet called {name}. See the sheets with orch sheets list.", "not_found")
    return meta


def _path(root: Path, meta: dict) -> Path:
    p = store._inside(root, meta["path"])
    if p is None:
        raise Refused(f"The file of {meta['id']} is gone ({meta['path']}).", "gone")
    return p


def _load(root: Path, meta: dict):
    path = _path(root, meta)
    try:
        return book.load(path)
    except Exception as e:  # noqa: BLE001 - the engine says "Zip Error ..." for parts it cannot read
        found = safety.parts(path)
        if found:
            raise Refused(
                f"orch cannot open {path.name}: it has {safety.describe(found)}, which orch cannot read. "
                "Open it in Excel instead.",
                "invalid",
            ) from None
        raise Refused(f"orch cannot open {path.name}: {str(e)[:200]}", "invalid") from None


def _source(root: Path, meta: dict, args) -> tuple[object, int, str | None]:
    """(model, revision, note): the shared copy with --remote (ORCH-3173), else the file here. Reading the file
    here of a shared sheet says that the shared copy may be newer."""
    if getattr(args, "remote", False):
        from . import share

        model, rev = share.remote_model(root, meta["id"])
        return model, rev, None
    note = (
        f"{meta['id']} is shared by link; the shared copy may be newer. Add --remote to read it."
        if meta.get("shared")
        else None
    )
    return _load(root, meta), meta["rev"], note


def _tabs(model) -> list[str]:
    return book.all_tabs(model)


def _tab(model, wanted: str | None) -> int:
    try:
        return book.resolve_tab(model, wanted)
    except LookupError as e:
        raise Refused(str(e), "not_found") from None


def _split(ref: str, tab: str | None) -> tuple[str | None, str]:
    """'Plan!B3' -> ('Plan', 'B3'); a --tab wins only when the ref names none."""
    if "!" in ref:
        t, r = ref.rsplit("!", 1)
        t = t.strip().strip("'")
        if tab and tab.lower() != t.lower():
            raise Refused(f"{ref} names tab {t} but --tab says {tab}. Use one of them.", "invalid")
        return t, r
    return tab, ref


def _cells(ref: str) -> tuple[int, int, int, int]:
    """'B2:H3' or 'B2' -> (row1, col1, row2, col2), ordered."""
    try:
        if ":" in ref:
            a, b = ref.split(":", 1)
            r1, c1 = book.parse_ref(a)
            r2, c2 = book.parse_ref(b)
        else:
            r1, c1 = r2, c2 = book.parse_ref(ref)
    except ValueError as e:
        raise Refused(f"{ref} is not a cell or range like B3 or A1:I9.", "invalid") from e
    r1, r2 = sorted((r1, r2))
    c1, c2 = sorted((c1, c2))
    if (r2 - r1 + 1) * (c2 - c1 + 1) > MAX_RANGE:
        raise Refused(f"{ref} has more than {MAX_RANGE:,} cells. Ask for a smaller range.", "too_large")
    return r1, c1, r2, c2


def _value(model, tab: int, r: int, c: int):
    return book.value(model, tab, r, c)


# The one rule for who did something is orch core's (orch.personid, ORCH-3473): agent:<tool> or human:<name or
# sign-in id>, letters of any language. This copy only serves an install without the core next to it; a core test
# keeps it equal to the core's.
_ACTOR_RULE = re.compile(r"(agent|human):(?! )[\w .@'-]{1,64}(?<! )")


def valid_actor(who) -> bool:
    """`who` may be written as who did something (the core's rule)."""
    try:
        from orch import personid
    except ImportError:
        import unicodedata

        return isinstance(who, str) and bool(_ACTOR_RULE.fullmatch(unicodedata.normalize("NFC", who)))
    return personid.valid_actor(who)


def login_actor(user) -> str:
    """`human:<computer login>` cleaned to the core's rule (umlauts kept), never empty."""
    try:
        from orch import personid
    except ImportError:
        name = re.sub(r"[^\w.@'-]", "_", user if isinstance(user, str) else "")[:64]
        return "human:" + (name or "user")
    return personid.login_actor(user)


def _actor(explicit: str | None) -> str:
    if explicit:
        link = explicit.startswith("link:") and re.fullmatch(r"link:[A-Za-z0-9_.@ -]{1,64}", explicit)
        if not (link or valid_actor(explicit)):
            raise Refused(f"'{explicit}' is not a valid name for who made the change.", "invalid")
        return explicit
    agent = os.environ.get("ORCH_AGENT")
    if os.environ.get("ORCH_RUN") or agent:
        return "agent:" + (re.sub(r"[^A-Za-z0-9_.@-]", "_", agent or "helper")[:64] or "helper")
    try:
        import getpass

        user = getpass.getuser()
    except Exception:  # noqa: BLE001
        user = "user"
    return login_actor(user)


def _ticket(root: Path, ref: str) -> tuple[str, str | None]:
    """A ticket id or key -> (id, key), through the core."""
    try:
        from orch import tickets

        tid = tickets.resolve(root, ref.strip())
    except Exception as e:  # noqa: BLE001 - the core's Refused already says what to do
        if e.__class__.__name__ == "Refused":
            raise Refused(str(e), "not_found") from None
        tid = ref.strip()
    f = root / ".orch" / "tickets" / f"{tid}.json"
    if not (isinstance(tid, str) and re.fullmatch(r"t_[a-z0-9]{4,16}", tid) and f.is_file()):
        raise Refused(f"Ticket {ref} doesn't exist. Run orch ticket list to see your tickets.", "not_found")
    try:
        key = json.loads(f.read_text(encoding="utf-8")).get("key")
    except (OSError, ValueError):
        key = None
    return tid, key if isinstance(key, str) else None


# ---------- the commands ----------


def cmd_list(root: Path, args) -> tuple[dict, str]:
    sheets = store.list_sheets(root)
    text = (
        "\n".join(
            f"{s['id']}  rev {s['rev']}  {s['path']}"
            + (f"  {s['ticket_key']}" if s.get("ticket_key") else "")
            for s in sheets
        )
        or "No sheets yet."
    )
    return {"sheets": sheets}, text + "\nNext: orch sheets range <sheet> A1:J20  (or orch sheets new <name>)"


def cmd_new(root: Path, args) -> tuple[dict, str]:
    sid = store.slug(args.name)
    ticket = _ticket(root, args.ticket) if args.ticket else None
    by = _actor(args.by)
    note = None
    if args.from_file:
        with store.writing(root):  # check and register in one step: two news never race
            if store.get(root, sid) is not None:
                raise Refused(
                    f"A sheet called {sid} is there already. Read it with orch sheets range {sid} A1:J20.",
                    "conflict",
                )
            src = (root / args.from_file).resolve()
            try:
                rel = src.relative_to(root.resolve()).as_posix()
            except ValueError:
                raise Refused("The file must be inside this workspace.", "invalid") from None
            if src.suffix.lower() != ".xlsx" or not src.is_file() or (root / args.from_file).is_symlink():
                raise Refused(f"{args.from_file} is not an .xlsx file in this workspace.", "invalid")
            same = next((s for s in store.list_sheets(root) if (root / s["path"]).resolve() == src), None)
            if same:
                raise Refused(f"{rel} is already the sheet {same['id']}. Use that name.", "conflict")
            _load(root, {"id": sid, "path": rel})  # it must open
            found = safety.parts(src)
            if found:
                note = safety.refusal(src, found).replace(
                    "Nothing was changed. ", "orch can read it but will not write it. "
                )
            reg = store._registry(root, strict=True)
            entry = {
                "path": rel,
                "rev": 0,
            }  # no fingerprint: not orch's file yet, its first write backs it up
            if args.title:
                entry["title"] = args.title[:120]
            if ticket:
                entry["ticket"], entry["ticket_key"] = ticket[0], ticket[1] or ticket[0]
            reg[sid] = entry
            store._write_registry(root, reg)
            store.record(root, {"sheet": sid, "by": by, "what": "new", "text": f"added {rel}", "rev": 0})
    else:
        if store.get(root, sid) is not None:
            raise Refused(
                f"A sheet called {sid} is there already. Read it with orch sheets range {sid} A1:J20.",
                "conflict",
            )
        try:
            store.new_sheet(root, args.title, by, sid=sid, tab=args.tab, ticket=ticket)
        except ValueError as e:
            raise Refused(str(e), "conflict") from None
        rel = f"{store.FOLDER}/{sid}.xlsx"
    out: dict = {"sheet": sid, "file": rel, "revision": 0}
    if ticket:
        out["ticket"] = ticket[1] or ticket[0]
        try:
            store.link_ticket(root, sid, ticket[0])
        except Exception:  # noqa: BLE001 - the sheet is made; say how to link it
            miss = f"The sheet was made, but orch could not put it on {out['ticket']}. Try again later."
            note = f"{note} {miss}" if note else miss
    if note:
        out["note"] = note
    text = f"Made {sid} ({rel})." + (f"\n{note}" if note else "")
    return out, text + f'\nNext: orch sheets set {sid} A1 "<text>"'


def cmd_get(root: Path, args) -> tuple[dict, str]:
    meta = _sid(root, args.sheet)
    model, rev, note = _source(root, meta, args)
    tabname, ref = _split(args.ref, args.tab)
    tab = _tab(model, tabname)
    r, c, r2, c2 = _cells(ref)
    if (r, c) != (r2, c2):
        raise Refused(f"get reads one cell. For {ref} use orch sheets range {meta['id']} {ref}.", "invalid")
    ref = book.col_name(c) + str(r)
    typed = model.get_cell_content(tab, r, c)
    out = {
        "sheet": meta["id"],
        "tab": _tabs(model)[tab],
        "ref": ref,
        "value": _value(model, tab, r, c),
        "shown": model.get_formatted_cell_value(tab, r, c),
        "revision": rev,
    }
    if typed.startswith("="):
        out["formula"] = typed
    if note:
        out["note"] = note
    return out, f"{ref} = {out['shown']}" + (
        f"  ({typed})" if "formula" in out else ""
    ) + f"  revision {rev}" + (f"\n{note}" if note else "")


def cmd_range(root: Path, args) -> tuple[dict, str]:
    meta = _sid(root, args.sheet)
    model, rev, note = _source(root, meta, args)
    tabname, ref = _split(args.ref, args.tab)
    tab = _tab(model, tabname)
    r1, c1, r2, c2 = _cells(ref)
    cells = [[_value(model, tab, r, c) for c in range(c1, c2 + 1)] for r in range(r1, r2 + 1)]
    out: dict = {
        "sheet": meta["id"],
        "tab": _tabs(model)[tab],
        "range": f"{book.col_name(c1)}{r1}:{book.col_name(c2)}{r2}",
        "cells": cells,
        "revision": rev,
    }
    if args.formulas:
        out["formulas"] = [
            [
                (t if (t := model.get_cell_content(tab, r, c)).startswith("=") else None)
                for c in range(c1, c2 + 1)
            ]
            for r in range(r1, r2 + 1)
        ]
    if args.shown:
        out["shown"] = [
            [model.get_formatted_cell_value(tab, r, c) for c in range(c1, c2 + 1)] for r in range(r1, r2 + 1)
        ]
    filled = sum(1 for _ in model.get_all_cells())
    if filled > BIG_SHEET:
        note = f"This file has {filled:,} filled cells; orch gets slow above {BIG_SHEET:,}."
    if note:
        out["note"] = note
    text = "\n".join(
        "\t".join("" if v is None else str(v) for v in row) for row in (out.get("shown") or cells)
    )
    return out, text + f"\nrevision {rev}" + (f"\n{note}" if note else "")


def _typed(v) -> str:
    """A JSON value -> what a person would type into the cell."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, float)):
        return repr(v) if isinstance(v, float) else str(v)
    if isinstance(v, str):
        return v
    raise Refused("Values are numbers, text, true/false or null (clears the cell).", "invalid")


def cmd_set(root: Path, args) -> tuple[dict, str]:
    meta = _sid(root, args.sheet)
    given = [x is not None for x in (args.value, args.values, args.formula)]
    if sum(given) != 1:
        raise Refused(
            "Say what to write: a value, --values '<json>' or --formula '=...' (exactly one).", "invalid"
        )
    tabname, ref = _split(args.ref, args.tab)
    r1, c1, r2, c2 = _cells(ref)
    rows, cols = r2 - r1 + 1, c2 - c1 + 1
    if args.values is not None:
        try:
            data = json.loads(args.values)
        except ValueError:
            raise Refused("--values is not JSON. Example: --values '[4, \"COP\", 4700]'", "invalid") from None
        if not isinstance(data, list):
            data = [[data]]
        elif data and not any(isinstance(x, list) for x in data):
            data = [data] if rows == 1 else [[x] for x in data] if cols == 1 else [data]
        if len(data) != rows or any(not isinstance(row, list) or len(row) != cols for row in data):
            raise Refused(
                f"{ref} is {rows} row(s) by {cols} column(s); --values must have that shape.", "invalid"
            )
        grid = [[_typed(v) for v in row] for row in data]
    else:
        text = args.formula if args.formula is not None else args.value
        if args.formula is not None and not text.startswith("="):
            text = "=" + text
        grid = [[text] * cols for _ in range(rows)] if args.formula is None else None
        if grid is None:  # a formula's references would have to move per cell; keep it to one cell
            if (rows, cols) != (1, 1):
                raise Refused(
                    "--formula writes one cell. For a range, give --values with one formula per cell.",
                    "invalid",
                )
            grid = [[text]]
    cells = {f"{book.col_name(c1 + j)}{r1 + i}": grid[i][j] for i in range(rows) for j in range(cols)}
    if getattr(args, "remote", False):
        from . import share

        res = share.remote_set(root, meta["id"], tabname, cells, _actor(args.by), args.if_revision)
    else:
        res = store.set_cells(root, meta["id"], tabname, cells, _actor(args.by), args.if_revision)
    values = res["values"]
    errors = {
        k: v
        for k, v in values.items()
        if isinstance(v, str) and v.startswith("#") and cells[k].startswith("=")
    }
    out: dict = {
        "sheet": meta["id"],
        "tab": res["tab"],
        "changed": res["changed"],
        "values": values,
        "revision": res["rev"],
    }
    for k in ("backup", "note"):
        if res.get(k):
            out[k] = res[k]
    if errors:
        out["errors"] = errors
    text = (
        f"Changed {len(res['changed'])} cell(s); revision {res['rev']}."
        if res["changed"]
        else f"Nothing changed; revision {res['rev']}."
    )
    if errors:
        text += "\nCareful: " + ", ".join(f"{k} shows {v}" for k, v in errors.items())
    if res.get("note"):
        text += "\n" + res["note"]
    remote = " --remote" if getattr(args, "remote", False) else ""
    return out, text + f"\nNext: orch sheets range {meta['id']} {ref}{remote}"


def cmd_history(root: Path, args) -> tuple[dict, str]:
    meta = _sid(root, args.sheet) if args.sheet else None
    items = store.changes(root, meta["id"] if meta else None, args.limit)
    text = (
        "\n".join(
            f"rev {c.get('rev', '?')}  {c.get('by', '?')}  "
            + (
                f"{c.get('ref')}: {c.get('old')!s} -> {c.get('new')!s}"
                if c.get("what") == "cell"
                else "changed outside orch"
                if c.get("what") == "file"
                else c.get("text") or c.get("what", "")
            )
            for c in items
        )
        or "No changes yet."
    )
    return {"changes": items}, text


def _until(iso) -> str:
    return f" until {str(iso)[:10]}" if iso else ""


def cmd_share(root: Path, args) -> tuple[dict, str]:
    meta = _sid(root, args.sheet)
    can = "look" if args.view_only else "change"
    out = share.share(root, meta["id"], can, args.days, args.private_network, args.reset)
    who = "can look and change cells (they type their name once)" if can == "change" else "can only look"
    head = {
        "shared": f"Shared {meta['id']}. The copy behind this link counts from now on.",
        "kept": f"{meta['id']} is shared already; same link.",
        "reset": f"Made new links for {meta['id']}; every old link stopped working.",
    }[out["did"]]
    text = (
        f"{head}\nAnyone with this link {who}{_until(out.get('expires_at'))}:\n{out['link']}"
        + (
            f"\nThe sheet's address (without its key) is on {out['ticket']} under References."
            if out.get("ticket")
            else ""
        )
        + f"\nNext: send the link yourself; helpers use orch sheets range {meta['id']} A1:J20 --remote"
        + (
            f"; a link that can only look: orch sheets share {meta['id']} --view-only"
            if can == "change"
            else ""
        )
    )
    return out, text


def _made_plain(out: dict) -> str:
    cells = out.get("made_plain") or []
    if not cells:
        return ""
    more = f" and {len(cells) - 10} more" if len(cells) > 10 else ""
    return (
        f"\nSafety: {len(cells)} formula(s) typed on the link reach outside the sheet (links, web or other programs); "
        f"orch made them plain text so they never run when you open the file: {', '.join(cells[:10])}{more}."
    )


def cmd_unshare(root: Path, args) -> tuple[dict, str]:
    meta = _sid(root, args.sheet)
    out = share.unshare(root, meta["id"], args.discard)
    rev = f" at revision {out['revision']}" if out.get("revision") is not None else ""
    return (
        out,
        f"Stopped sharing {meta['id']}; every link to it stopped. The sheet is only here now{rev}."
        + _made_plain(out)
        + (f"\nNext: orch sheets range {meta['id']} A1:J20"),
    )


def cmd_pull(root: Path, args) -> tuple[dict, str]:
    meta = _sid(root, args.sheet)
    out = share.pull(root, meta["id"])
    return out, (
        f"Brought the shared copy of {meta['id']} here (revision {out['revision']}, {out['changes']} new change(s))."
        + _made_plain(out)
        + f"\nNext: orch sheets history {meta['id']}"
    )


COMMANDS = {
    "list": cmd_list,
    "new": cmd_new,
    "get": cmd_get,
    "set": cmd_set,
    "range": cmd_range,
    "history": cmd_history,
    "share": cmd_share,
    "unshare": cmd_unshare,
    "pull": cmd_pull,
}


def add_parsers(sub) -> None:
    """Register the six commands on cli.py's subparsers."""
    p = sub.add_parser("list", help="Every sheet with its revision.")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("new", help="Make a new sheet, or register an .xlsx of this workspace (--from).")
    p.add_argument("--ticket")
    p.add_argument("--title")
    p.add_argument("--tab", help="name of the first tab")
    p.add_argument("--from", dest="from_file", metavar="FILE")
    p.add_argument("--by")
    p.add_argument("--json", action="store_true")
    p.add_argument("name")
    for name, help_ in (
        ("get", "One cell: value, what it shows and its formula."),
        ("range", "The values of a range, row by row."),
    ):
        p = sub.add_parser(name, help=help_)
        p.add_argument("--tab")
        p.add_argument("--remote", action="store_true", help="the shared copy (a sheet shared by link)")
        p.add_argument("--json", action="store_true")
        if name == "range":
            p.add_argument("--formulas", action="store_true", help="also the formulas")
            p.add_argument("--shown", action="store_true", help="also the values as shown (formats)")
        p.add_argument("sheet")
        p.add_argument("ref")
    p = sub.add_parser("set", help="Write a value, several values (--values) or a formula (--formula).")
    p.add_argument("--tab")
    p.add_argument("--values")
    p.add_argument("--formula")
    p.add_argument("--if-revision", type=int)
    p.add_argument("--remote", action="store_true", help="write the shared copy (a sheet shared by link)")
    p.add_argument("--by")
    p.add_argument("--json", action="store_true")
    p.add_argument("sheet")
    p.add_argument("ref")
    p.add_argument("value", nargs="?")
    p = sub.add_parser("share", help="Share a sheet by private link (needs a connected publish server).")
    p.add_argument("--view-only", action="store_true", help="a link that can only look")
    p.add_argument("--days", type=int, help="how long the link works (1-90, default 7)")
    p.add_argument(
        "--private-network", action="store_true", help="the link opens only on the private network"
    )
    p.add_argument("--reset", action="store_true", help="new links; every old link stops working")
    p.add_argument("--json", action="store_true")
    p.add_argument("sheet")
    p = sub.add_parser("unshare", help="Stop sharing: bring the shared copy back here and close every link.")
    p.add_argument("--discard", action="store_true", help="stop without bringing the shared copy back")
    p.add_argument("--json", action="store_true")
    p.add_argument("sheet")
    p = sub.add_parser("pull", help="Bring the shared copy of a sheet here (with who changed what).")
    p.add_argument("--json", action="store_true")
    p.add_argument("sheet")
    p = sub.add_parser("history", help="Who changed which cells, newest first.")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--json", action="store_true")
    p.add_argument("sheet", nargs="?")


def run(root: Path, args) -> int:
    try:
        try:
            data, text = COMMANDS[args.cmd](root, args)
        except safety.Unsafe as e:
            raise Refused(str(e), "refused") from None
        except store.Conflict as e:
            raise Refused(str(e), "conflict") from None
        except store.Shared as e:
            raise Refused(str(e), "shared") from None
        except share.Refused as e:
            raise Refused(str(e), e.code) from None
        except orchcli.Refused as e:  # orch's own words (publish not connected, a name taken, ...)
            raise Refused(str(e), "refused") from None
        except TimeoutError as e:
            raise Refused(str(e), "busy") from None
        except FileNotFoundError:
            raise Refused("The sheet's file is gone. See the sheets with orch sheets list.", "gone") from None
        except LookupError as e:
            raise Refused(str(e).strip("'\""), "not_found") from None
        except ValueError as e:
            raise Refused(str(e), "invalid") from None
        except RuntimeError as e:  # a state folder is a link or not a folder: store says it in plain words
            raise Refused(str(e), "refused") from None
        except OSError:  # Windows: Excel or OneDrive holds the file, the replace is denied
            raise Refused(
                "The file may be open in another program: close it and try again.", "busy"
            ) from None
    except Refused as e:
        msg = str(e)
        if args.json:
            print(json.dumps({"error": msg, "code": e.code}, ensure_ascii=False))
        else:
            print(f"Refused: {msg}", file=sys.stderr)
        return 2
    print(json.dumps(data, ensure_ascii=False) if args.json else text)
    return 0
