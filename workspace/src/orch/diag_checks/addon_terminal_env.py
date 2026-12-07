"""An add-on that still carries a terminal app's environment (report r-1206-1524-t_n7ktu3, ORCH-3317): it was
started with that terminal's variables or PATH folders, so it may end when the terminal quits and its
helper runs may start the terminal's wrapper instead of the agent program."""

from orch.diag_checks import data, verdict

NAME = "addon_terminal_env"
FIX = "Start the add-ons again so they get a clean start: orch restart"


def check(snap):
    rows = data(snap, "services").get("services")
    if rows is None:
        return verdict(NAME, "cannot_check", "services were not collected")
    bad, seen = [], 0
    for w in rows:
        for a in w.get("addons") or []:
            marks = a.get("terminal")
            if marks is None or not a.get("alive"):
                continue
            seen += 1
            if marks:
                bad.append(
                    f"{a.get('addon')} in {w.get('workspace')} (pid {a.get('pid')}): {', '.join(marks)}"
                )
    if bad:
        return verdict(NAME, "problem", "an add-on runs with a terminal's environment", bad)
    if not seen:
        return verdict(NAME, "cannot_check", "no running add-on whose environment could be read")
    return verdict(NAME, "ok", f"{seen} add-on(s), none with a terminal's environment")
