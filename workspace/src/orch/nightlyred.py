"""Red nightly runs of checks that are never required: the quarantined checks (ORCH-2363) and the known flaws
of held package versions (ORCH-6325). Each opens one ticket, or notes the open one. The release keeper
(releasekeeper._pass) asks both on every pass."""

from __future__ import annotations

from typing import TYPE_CHECKING

from orch import ghmerge
from orch.errors import Refused

if TYPE_CHECKING:
    from orch import releasekeeper


def quarantine_red(w: releasekeeper.World, st: dict, role: str) -> list[str]:
    """The quarantined checks (ORCH-2363, quarantine.yml) are never required: the newest finished nightly run
    that is red opens one Backlog ticket with "later" in its title (not started, no revert, no rerun); while
    that ticket is open each further red run adds a note to it. Once per run."""
    from orch import releasekeeper

    try:  # a repository without the quarantine workflow has nothing to say here
        rows = [
            r for r in w.runs(releasekeeper.QUARANTINE_FILE, "schedule") if r.get("status") == "completed"
        ]
    except Refused:
        return []
    if not rows:
        return []
    r = max(rows, key=lambda x: str(x.get("createdAt")))
    if r.get("conclusion") in ("success", "skipped", "cancelled"):
        return []
    rid = str(r.get("databaseId") or r.get("url") or r.get("createdAt"))
    if st.get("quarantine_red_run") == rid:
        return []
    st["quarantine_red_run"] = rid
    sha = str(r.get("headSha") or "")[:8]
    note = (
        f"The nightly quarantine run on develop {sha} is red: {r.get('url')}. These checks are out of the "
        "merge queue because they are flaky (docs/ci-checks.md, Quarantine). Fix one, see it green in the "
        "quarantine run, then move it back into ci.yml / addons.yml in the same pull request."
    )
    cur = releasekeeper.open_red_ticket(w.tickets(), releasekeeper.QUARANTINE_WORDS)
    if cur:
        key = str(cur.get("key") or cur["id"])
        w.note(key, f"Release keeper: still red. {note}")
        return [f"quarantine run red on develop {sha}: noted on {key}"]
    tid = w.new_ticket(
        role,
        releasekeeper.QUARANTINE_WORDS,
        note,
        "Every quarantined check is green and back in the merge queue",
        start=False,
    )
    if not tid or str(tid).startswith("not opened"):
        st.pop("quarantine_red_run", None)  # tried again next pass
        return [f"quarantine run red on develop {sha}: the later ticket was {tid or 'not opened'}"]
    return [f"quarantine run red on develop {sha}: opened later ticket {tid}"]


def flaws_red(w: releasekeeper.World, st: dict, role: str) -> list[str]:
    """The known-flaw check (ORCH-6325): a red newest finished nightly run opens one ticket and starts its
    helper; while that ticket is open each further red run adds a note to it. Once per run."""
    from orch import releasekeeper

    try:  # a repository without the workflow has nothing to say here
        rows = [r for r in w.runs(ghmerge.FLAWS_FILE, "schedule") if r.get("status") == "completed"]
    except Refused:
        return []
    if not rows:
        return []
    r = max(rows, key=lambda x: str(x.get("createdAt")))
    if r.get("conclusion") in ("success", "skipped", "cancelled"):
        return []
    rid = str(r.get("databaseId") or r.get("url") or r.get("createdAt"))
    if st.get("flaws_red_run") == rid:
        return []
    sha = str(r.get("headSha") or "")[:8]
    note = (
        f"The known-flaws check on develop {sha} is red: {r.get('url')}. Its log names each held package "
        "version with a fixed version (or says the OSV database did not answer: then run it again). Raise "
        "those in the uv.lock files (uv lock --upgrade-package <name>), remake "
        "workspace/tested-versions.txt with scripts/tested_versions.py, and open a normal pull request."
    )
    cur = releasekeeper.open_red_ticket(w.tickets(), releasekeeper.FLAWS_WORDS)
    if cur:
        key = str(cur.get("key") or cur["id"])
        w.note(key, f"Release keeper: still red. {note}")
        st["flaws_red_run"] = rid
        return [f"known-flaws run red on develop {sha}: noted on {key}"]
    tid = w.new_ticket(
        role, releasekeeper.FLAWS_WORDS, note, "The known-flaws run on develop is green", small=True
    )
    if not tid or str(tid).startswith("not opened"):
        return [f"known-flaws run red on develop {sha}: the ticket was {tid or 'not opened'}"]  # next pass
    st["flaws_red_run"] = rid
    return [f"known-flaws run red on develop {sha}: opened ticket {tid}"]
