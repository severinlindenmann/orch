"""The complete step-2 sync surface; everything else stays local."""

import os
import re
import unicodedata
from pathlib import Path

from .scan import norm_segment

NEVER_SYNCED = [
    ".gitignore",
    ".local-id",
    "me/",
    "chat/",
    "secrets/",
    "run/",
    "inbox/",
    "inbox-seen.json",
    "inbox-notes.json",
    "outbox/",
    "addons/",
    "local/",
    "harness/",
    "evidence/",
    "tickets/*/evidence/",
    "tmp-refresh/",
    "tmp-sync/",
    "config.toml",
    "addons.json",
    "*.lock",
    ".lock-*",
    ".tmp-*",
]
TICKET = re.compile(r"tickets/t_[a-z0-9]{6,16}\.json")
# One folder or file name of a ticket's file (ORCH-6557): letters of every script, as the person wrote them. Never a
# character one of the three systems refuses or reads as a path (Windows: \\ : * ? " < > |), a control or line
# character, a half letter of an old encoding, a direction mark that turns a name around, or a code that is no letter.
_NAME = (
    r'[^/\\:*?"<>|\x00-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069\ud800-\udfff\ufdd0-\ufdef\ufffe\uffff]{1,255}'
)
NAME_BYTES = (
    255  # what Linux keeps of one name in UTF-8; macOS and Windows count letters and keep at least as much
)
ARTIFACT = re.compile(rf"tickets/t_[a-z0-9]{{6,16}}/artifacts/{_NAME}(?:/{_NAME})*")
SECRET = re.compile(
    r"\.env.*|.*\.(pem|key|p8|p12|pfx|kdbx)|id_rsa.*|id_ed25519.*|credentials.*", re.IGNORECASE
)
RESERVED = re.compile(r"(con|prn|aux|nul|conin\$|conout\$|com[0-9]|lpt[0-9])(?:\..*)?", re.IGNORECASE)
# the short name Windows gives .git, .gitmodules ... (git~1, gi7eba~1): git reads it as that file
GIT_NAMES = (".git", ".gitattributes", ".gitmodules", ".gitignore")
SHORT_GIT = re.compile(r"gi[a-z0-9]{0,6}~[0-9]+")
ARTIFACT_FOLDER = re.compile(r"tickets/t_[a-z0-9]{6,16}/artifacts/[^/]+(?:/[^/]+)*")
ODD_NAME = "the name has characters sync can't send"
LONG_NAME = "the name is too long to sync"
KEPT_NAME = "files with such a name stay on this computer"
NO_TICKET = "its ticket is not in this workspace"
SAME_NAME = "another file has the same name in other letters"


def _forms(name):
    """The name as other systems may read it: small letters, and the one form scan compares (.ＧＩＴ, .g<nothing>it)."""
    return {name.lower(), *re.split(r"[/\\]", norm_segment(name))}


def _temporary(form):
    """orch's own temp and lock files, and the owner file an Office program puts beside an open document."""
    return form.startswith((".lock-", ".tmp-", "~$"))


def _git(form):
    return form in GIT_NAMES or bool(SHORT_GIT.fullmatch(form))


def _kept(form):
    """Named like a password or key file, or like a lock."""
    return bool(SECRET.fullmatch(form)) or form.endswith(".lock")


def _good(name):
    return len(name.encode("utf-8", "replace")) <= NAME_BYTES and not any(
        form in ("", ".", "..")
        or form.endswith((".", " "))
        or RESERVED.fullmatch(form)
        or _git(form)
        or _kept(form)
        or _temporary(form)
        for form in _forms(name)
    )


def allowed(path):
    if path == "ticket-counter.json" or TICKET.fullmatch(path):
        return True
    return bool(ARTIFACT.fullmatch(path)) and all(_good(p) for p in path.split("/")[3:])


def new_letter(path):
    """A character this computer's Unicode does not know yet: a Mac may refuse to write such a name. Asked only before
    a file is saved for the first time: what one computer accepted, another never takes away again."""
    return any(unicodedata.category(c) == "Cn" for c in path)


def left_here(path):
    """Why a ticket's file stays here because of its name, in one of the reasons above; None for a file that is
    saved, and for git's files and temp files (nothing of the person's)."""
    if not ARTIFACT_FOLDER.fullmatch(path) or (allowed(path) and not new_letter(path)):
        return None
    names = path.split("/")[3:]
    forms = {form for name in names for form in _forms(name)}
    if any(_git(f) or _temporary(f) for f in forms):
        return None
    if any(_kept(f) for f in forms):
        return KEPT_NAME
    if any(len(n.encode("utf-8", "replace")) > NAME_BYTES for n in names):
        return LONG_NAME
    return ODD_NAME


def shown(path):
    """The path as text that can be written down: Linux also keeps names in an old encoding, which are no letters."""
    return path.encode("utf-8", "surrogateescape" if os.name != "nt" else "replace").decode(
        "utf-8", "replace"
    )


def beside(path, suffix, letters=None):
    """`path` with `suffix` before its type, for a second file next to it. Its stem gets shorter when the name would
    not fit on every disk (`letters`: at most so many of it stay)."""
    p = Path(path)
    end = suffix + p.suffix[:20]
    stem = p.stem[:letters].encode("utf-8", "replace")[: NAME_BYTES - len(end.encode("utf-8", "replace"))]
    return p.with_name(stem.decode("utf-8", "ignore") + end).as_posix()
