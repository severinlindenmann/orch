"""ORCH-5834: the ticket files another computer removed here in the last day (.orch/run/sync/removed.json, never
synced). The question "Many files were removed" counts them too, so five files per pass, pass after pass, do not
go past it. What the person removed on this computer, or said Delete them to, is not in it."""

from datetime import datetime

from . import paths, repo

FILE = "run/sync/removed.json"
DAY = 24 * 60 * 60
KEEP = 1000  # rows; far above the limit that asks


def _seconds(now):
    return datetime.fromisoformat(str(now)).timestamp()


def _rows(root, now):
    """[(when, path, blob)] of the last day. A file that cannot be read counts nothing: it only adds a question."""
    from . import cli

    try:
        rows = cli.read(root, "removed").get("rows")
    except (ValueError, OSError, RecursionError):
        return []
    return [
        tuple(r)
        for r in (rows if isinstance(rows, list) else [])
        if isinstance(r, list)
        and [type(x) for x in r] in ([float, str, str], [int, str, str])
        and _seconds(now) - r[0] < DAY
    ]


def recent(root, now, present):
    """The paths removed in the last day. `present`: {path: (mode, blob)} of the files here now; one that is back as
    it was does not count."""
    return sorted({p for _, p, blob in _rows(root, now) if (present.get(p) or (None, None))[1] != blob})


def note(root, now, old, new, allowed):
    """After a pass applied `new` over `old`: remember what went (cut to less than half counts, as in
    step.gone). `allowed`: "path:blob" of removals the person said yes to."""
    from . import step

    went = [p for p in step.gone(old, new, root) if f"{p}:{old[p][1]}" not in allowed]
    if went:
        rows = _rows(root, now) + [(_seconds(now), p, old[p][1]) for p in went]
        step.write(root, FILE, step.encoded({"rows": [list(r) for r in rows[-KEEP:]]}))


def forget(root):
    """The person looked at the removals (Delete them): the count starts again."""
    repo.safe(root, FILE).unlink(missing_ok=True)


def words(gone, before):
    """The question, with what went earlier when that is why it is asked."""
    more = f", and {before} more in the last day" if before else ""
    return f"Many files were removed ({gone}{more}). Apply?"


def many(gone, old, before, *, incoming=False):
    """incoming.many_removed with the removals of the last day (`before`, paths) counted in."""
    from .incoming import many_removed

    if not gone:
        return False  # nothing goes now: nothing to ask
    if not before:
        return many_removed(gone, old, incoming=incoming)
    every = [*old, *(p for p in before if p not in old and paths.ARTIFACT.fullmatch(p))]
    return many_removed(sorted({*gone, *before}), every, incoming=incoming)
