"""ORCH-3868: the one list of what can stop Backup from reaching its storage (ORCH-3834's kinds).

A failed push, fetch or ls-remote is exactly one of these kinds (repo.classify, repo.RemoteFailed), saved as the
state's last_error. Everything that shows it reads its words and its behaviour from here, never its own copy:
the status (Backup page, Sync card, `orch sync status`), the Needs row, the history line and the loop's back-off.

Per kind:
- shown: "offline" when waiting fixes it (sync tries again on its own), "problem" when the person must act.
- status: the status line with its one next step (R8.4).
- history: the short line of the sync history.
- needs: the Needs row's text, only for a kind the person must act on (it carries a Look again button; waiting
  kinds clear by themselves at the next pass that reaches the storage).
"""

from dataclasses import dataclass

OFFLINE, TIMEOUT, AUTH, NOT_FOUND, REJECTED = "offline", "timeout", "auth", "not-found", "rejected"


@dataclass(frozen=True)
class Problem:
    kind: str
    shown: str
    status: str
    history: str
    needs: str | None = None


LIST = {
    p.kind: p
    for p in (
        Problem(
            OFFLINE,
            "offline",
            "Backup can't reach the other place right now. It tries again on its own",
            "could not reach your storage",
        ),
        Problem(
            TIMEOUT,
            "offline",
            "Your storage took too long to answer. Backup tries again on its own",
            "your storage took too long to answer",
        ),
        Problem(
            AUTH,
            "problem",
            "Your storage did not accept the sign-in. Sign in to it with git on this computer"
            " (or renew the token), then back up again",
            "your storage did not accept the sign-in",
            "Backup can't send your copy: your storage did not accept the sign-in. Sign in to it with git on this"
            " computer (or renew the token), then press Look again.",
        ),
        Problem(
            NOT_FOUND,
            "problem",
            "Nothing was found at the Backup address. Check the address, and that your sign-in may see it",
            "nothing found at the Backup address",
            "Backup can't send your copy: nothing was found at its address. Check the address in Settings, and"
            " that your sign-in may see it, then press Look again.",
        ),
        Problem(
            REJECTED,
            "problem",
            "Your storage refused the backup (a rule there blocks it). Allow changes to the orch-state branch there",
            "your storage refused the backup",
            "Backup can't send your copy: a rule at your storage blocks it. Allow changes to the orch-state branch"
            " there, then press Look again.",
        ),
    )
}
KINDS = tuple(LIST)


def of(error):
    """The Problem for a state's last_error, or None (no error, or one that is not about the storage)."""
    return LIST.get(error) if isinstance(error, str) else None


def shown(error):
    """'offline' or 'problem' for a storage problem; None otherwise."""
    p = of(error)
    return p.shown if p else None


def status_line(error):
    """The status line with its next step for a kind the person must act on, or a slow storage; None for plain
    offline (the page keeps its own short state line) and for anything else."""
    p = of(error)
    return p.status if p and p.kind != OFFLINE else None
