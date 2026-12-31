"""What a file shared with a group is: a picture of any kind, or one nobody can look inside (ORCH-6914).

The checks themselves (kind, size, passwords) are in chat_groups.check_file."""

from __future__ import annotations

import io
import zipfile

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
