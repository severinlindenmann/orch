"""What the Backup commands say to a person (ORCH-6599): one plain sentence, then the next step. `--json` prints the
data itself, so nothing here is ever read by a program."""

HELP = {
    "set": "turn Backup on or off, and choose where it goes and how often it runs",
    "status": "whether Backup runs and when it last worked",
    "now": "make a backup now",
    "look-again": "check again after a pause or a problem you fixed",
    "start": "start it in the background",
    "stop": "stop it in the background; the round that runs is finished first",
    "needs": "what Backup needs from you",
    "run": "the background loop itself (orch sync start runs it)",
    "view": "the data of the Backup card (for the dashboard, with --json)",
    "resolve": "choose which version of a file to keep when two computers changed it",
    "keep-key": "choose which ticket keeps its number when two have the same one",
    "take-remote": "go on from the other computer's history",
    "send-mine": "send this computer's copy again after the other one was emptied",
    "approve": "allow (or --ignore) one change of an add-on from another computer, as orch sync needs shows it",
    "address": "undo or keep a new backup address",
    "deleted": "say what happens to a ticket that is missing on the other side",
    "act": "what a click on the dashboard runs",
}


def started(r: dict) -> str:
    if r.get("off"):
        return "Backup is off here, so nothing starts.\nNext: turn it on with orch sync set --mode local"
    return "Backup runs in the background.\nNext: orch sync status"


def stopped(r: dict) -> str:
    again = "Start it again: orch sync start"
    if r.get("note"):
        return f"{r['note']}\nNext: orch sync status"
    return f"Backup is stopped.\n{again}" if r["stopped"] else f"Backup was not running.\n{again}"


def approved(r: dict) -> str:
    what = "Ignored" if "ignored" in r else "Allowed"
    return f"{what}: {r.get('ignored') or r.get('approved')} on {r['ticket']}.\nNext: orch sync needs"


def deleted(keep: bool) -> str:
    return ("The ticket stays." if keep else "The ticket stays deleted.") + "\nNext: orch sync needs"


def after(text: str, step: str) -> str:
    return f"{text}\nNext: {step}"


def more(message: str, cmd: str | None) -> str:
    """The last line of a refusal that names no command itself."""
    return "" if "orch " in message or not cmd else f"\nMore: orch sync {cmd} --help"
