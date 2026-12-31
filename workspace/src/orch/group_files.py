"""What a file shared with a group is: a picture of any kind, or one nobody can look inside (ORCH-6914).

The checks themselves (kind, size, passwords) are in chat_groups.check_file."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from orch.errors import Refused

# all a zip or Office file of a group may hold once unpacked: a member's tiny file could unpack to 256 MB, and
# the scan reads up to 5 seconds for each MB
UNPACK_MAX = 32 * 1024 * 1024

_PICTURE_BYTES = (b"GIF8", b"BM", b"II*\0", b"MM\0*", b"MM\0+", b"II+\0", b"\0\0\1\0", b"8BPS", b"\xff\x0a")
_PICTURE_NAMES = (".gif", ".bmp", ".tif", ".tiff", ".ico", ".psd", ".avif", ".jxl", ".jp2")


def is_picture(data: bytes, name: str) -> bool:
    """A picture of any kind, by its bytes or its name: only a person's click shares one (nobody reads what is
    on it)."""
    from orch import chat_groups

    kind = chat_groups.sniff(data, name)
    if kind is not None:  # a text that starts like a picture ("BMW prices") is a text
        return kind.startswith("image/")
    return (
        data.startswith(_PICTURE_BYTES)
        or data[4:12] in (b"ftypavif", b"ftypavis")
        or name.lower().endswith(_PICTURE_NAMES)
    )


def locked(data: bytes) -> bool:
    """A zip or an Office file with a password, or a broken zip: nobody can look inside (as a locked PDF)."""
    if data.startswith(b"\xd0\xcf\x11\xe0"):
        return "EncryptedPackage".encode("utf-16-le") in data
    if not data.startswith(b"PK"):
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            return any(i.flag_bits & 1 for i in z.infolist())
    except (zipfile.BadZipFile, OSError, ValueError, NotImplementedError):
        return True


def look(root: Path, m: dict) -> dict | None:
    """A member's file fetched and checked BEFORE groups.lock is taken: the scan can take minutes and must not
    hold up the group. {"raw", "mime"}, {"raw", "refused"}, {"raw": None} (could not be fetched), or None:
    nothing to look at (not a file for a group of ours, or a message `receive` drops)."""
    from orch import chat_groups, relay

    if m.get("type") != "file" or chat_groups.message_errors(m):
        return None
    b = m["body"]
    st = chat_groups._load(root)
    g = st["hosted"].get(b["group"]["id"])
    if g is None or b["group"]["host"] != chat_groups._me(root) or not isinstance(b.get("share"), dict):
        return None
    if chat_groups._pkey(m) in st["processed"] or m["id"] in g["origins"]:
        return None
    if g["msgs"] >= chat_groups.GROUP_MSGS_MAX or chat_groups.receive_errors(m, chat_groups._host_ctx(g)):
        return None
    raw = relay._fetch_blob(root, b.get("blob_id"), b.get("size"), b.get("sha256"))
    if raw is None:
        return {"raw": None}
    try:  # the member's person clicked; secrets are still refused
        return {"raw": raw, "mime": chat_groups.check_file(raw, file_name(b), host_side=True)}
    except Refused as e:
        return {"raw": raw, "refused": str(e)}


def file_name(b: dict) -> str:
    from orch import phone_view, relay

    return relay.safe_name(phone_view.redact(str(b.get("name", "file"))))[:120] or "file"


def _own(g: dict | None, oid) -> dict | None:
    """What the group keeps about the file this workspace shared as message `oid`."""
    files = [f for f in (g or {}).get("files", []) if f["origin_from"] == g["host"]]
    return next((f for f in files if f["oid"] == oid), None)


def is_own(g: dict | None, oid) -> bool:
    return _own(g, oid) is not None


def own_line(root: Path, g: dict, oid: str, path: Path, data: bytes, by: str, by_click: bool) -> None:
    """The chat line of the workspace that shared a file with its whole group (ORCH-6929): it names the file on
    the ticket, where the page opens it, and has the id of the group's message, so a phone shows both once. The
    same file sent twice in a row is one line."""
    from orch import chat_groups, history, relay, tickets

    f, tid = _own(g, oid), g["ticket"]
    if f is None:
        return
    try:
        before = _own(g, history.last_chat_id(tickets.load(root, tid)))
    except (Refused, OSError, ValueError):  # the file is with the group: never an error now
        before = None
    if before and (before["sha"], before["ttl"]) == (f["sha"], f["ttl"]):
        return
    if tool := tickets.agent_tool():  # an agent never shares as the person
        by = "agent:" + str(tool)
    elif by_click and not by.startswith("human:"):
        by = "human:owner"
    if path.resolve().parent == tickets.artifacts_path(root, tid).resolve():
        saved = path.name
    else:
        saved, _ = relay._attach_request_file(root, tid, f["name"], data, by)
    said = saved if saved and f["ttl"] in (f["name"], saved) else f"{f['ttl']} ({saved})" if saved else f["ttl"]
    chat_groups._history(root, tid, by, f"Group file: {said}", chat=True, mid=oid)
