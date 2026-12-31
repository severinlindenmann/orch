"""The chat preview of a shared file (contracts/publish-api.md "Chat preview cards"), made on this computer.

A preview is NOT encrypted. It says the kind of file ("A PDF from Finance", never its name). A picture is
a small cropped copy without any metadata. A line of text is in it only when the sender wrote one."""

from __future__ import annotations

import base64
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from orch import net
from orch.errors import Refused

SIZE = (1200, 630)
WINDOW = (40, 44, 1120, 542)  # the see-through part of the server's frame: x, y, width, height
MAX_IMAGE = 300 * 1024
TEXT_MAX = 160
MAX_PIXELS = 120_000_000  # a small file can unpack to far more than the computer has
KEEP = 50  # preview pictures kept in .orch/run/previews
PHOTO = {".jpg", ".jpeg", ".heic", ".heif"}
KINDS = {
    "picture": {".png", ".gif", ".webp", ".avif", ".tif", ".tiff", ".bmp", ".svg"},
    "pdf": {".pdf"},
    "document": {".doc", ".docx", ".odt", ".pages", ".rtf", ".txt", ".md"},
    "spreadsheet": {".xls", ".xlsx", ".ods", ".numbers", ".csv", ".tsv"},
    "presentation": {".ppt", ".pptx", ".odp", ".key"},
    "page": {".html", ".htm"},
    "video": {".mp4", ".mov", ".webm", ".m4v", ".mkv"},
    "audio": {".mp3", ".m4a", ".wav", ".ogg", ".flac", ".aac"},
    "archive": {".zip"},
}
MODES = ("page", "pixelate")
OLD_SERVER = "Your publish server can't show chat previews yet. Ask your admin to update it."


def kind_of(path: Path) -> str | None:
    """The kind a preview names, or None: nothing to show, the link keeps its private card."""
    if path.is_dir():
        return "page"
    ext = path.suffix.lower()
    if ext in PHOTO:
        return "photo"
    return next((k for k, exts in KINDS.items() if ext in exts), None)


def check_mode(path: Path, mode: str | None) -> None:
    """Refuse a mode that does not fit the file, before anything is uploaded."""
    kind = kind_of(path)
    if mode == "page" and kind != "pdf":
        raise Refused("--preview page shows the first page of a PDF. This file is not a PDF.")
    if mode == "pixelate" and kind not in ("photo", "picture"):
        raise Refused("--preview pixelate works for pictures only.")


def _sips(raw: bytes, suffix: str) -> bytes | None:
    """macOS reads HEIC and draws the first page of a PDF by itself; other systems: None."""
    tool = "/usr/bin/sips"
    if sys.platform != "darwin" or not Path(tool).exists():
        return None
    with tempfile.TemporaryDirectory(prefix="orch-preview-") as d:
        src, out = Path(d) / f"in{suffix}", Path(d) / "out.png"
        src.write_bytes(raw)
        if suffix != ".pdf" and not _sane(tool, src):
            return None
        cmd = [tool, "-s", "format", "png", "--resampleHeightWidthMax", "2400", str(src), "--out", str(out)]
        return _ran(cmd, out)


def _sane(tool: str, src: Path) -> bool:
    """The picture's size, read before anything is unpacked."""
    try:
        r = subprocess.run(
            [tool, "-g", "pixelWidth", "-g", "pixelHeight", str(src)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=20,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    sides = [int(n) for n in re.findall(rb"pixel(?:Width|Height): (\d+)", r.stdout)]
    return len(sides) == 2 and 0 < sides[0] * sides[1] <= MAX_PIXELS


def _is_heic(raw: bytes) -> bool:
    return raw[4:8] == b"ftyp" and raw[8:12] in (b"heic", b"heix", b"heim", b"heis", b"mif1", b"msf1")


def _pdftoppm(raw: bytes) -> bytes | None:
    tool = shutil.which("pdftoppm")
    if not tool:
        return None
    with tempfile.TemporaryDirectory(prefix="orch-preview-") as d:
        src, out = Path(d) / "in.pdf", Path(d) / "out"
        src.write_bytes(raw)
        return _ran(
            [tool, "-f", "1", "-singlefile", "-png", "-scale-to", "2400", str(src), str(out)],
            out.with_suffix(".png"),
        )


def _ran(cmd: list[str], out: Path) -> bytes | None:
    try:
        subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=60, check=True)
        return out.read_bytes()
    except (OSError, subprocess.SubprocessError):
        return None


def _open(raw: bytes):
    from PIL import Image, ImageOps

    # only plain picture formats: never one that starts another program (EPS)
    im = Image.open(io.BytesIO(raw), formats=("JPEG", "PNG", "GIF", "WEBP", "BMP", "TIFF", "AVIF"))
    if im.width * im.height > MAX_PIXELS:
        raise ValueError("too many pixels")
    im.draft("RGB", (SIZE[0] * 2, SIZE[1] * 2))  # a big JPEG is read small at once
    return ImageOps.exif_transpose(im)  # turned the way the photo app shows it


def _flat(im):
    """RGB on white, as new pixels only: nothing of the original's metadata comes along."""
    from PIL import Image

    im = im.convert("RGBA")
    out = Image.new("RGB", im.size, "#ffffff")
    out.paste(im, mask=im.getchannel("A"))
    return out


def picture(raw: bytes, mode: str | None, frame: bytes) -> bytes | None:
    """The finished 1200x630 JPEG: the picture inside the server's frame. None: it can't be read here."""
    try:
        from PIL import Image, ImageOps
    except ImportError:
        return None
    if mode == "page":
        raw = _sips(raw, ".pdf") or _pdftoppm(raw)
        if raw is None:
            return None
    x, y, w, h = WINDOW
    try:
        if _is_heic(raw):  # Pillow can't read it, macOS can; nothing else goes to another program
            raw = _sips(raw, ".heic")
            if raw is None:
                return None
        im = _open(raw)
        card = Image.new("RGB", SIZE, "#cfd6de")
        if mode == "page":  # the top of the page, on a grey desk
            page = _flat(im)
            wide = 560
            page = page.resize((wide, max(1, round(page.height * wide / page.width))), Image.LANCZOS)
            card.paste(page.crop((0, 0, wide, min(page.height, h - 40))), (x + (w - wide) // 2, y + 40))
        else:
            im = ImageOps.fit(im, (w, h), Image.LANCZOS)
            im = _flat(im)
            if mode == "pixelate":  # 14 x 7 flat tiles: a blur could still be read
                im = im.resize((14, 7), Image.BOX).resize((w, h), Image.NEAREST)
            card.paste(im, (x, y))
        top = Image.open(io.BytesIO(frame), formats=("PNG",))  # the server draws a PNG, nothing else is read
        if top.size != SIZE:  # before it is unpacked
            return None
        top = top.convert("RGBA")
        card.paste(top, mask=top.getchannel("A"))
        for quality in (86, 76, 64, 50, 35):
            out = io.BytesIO()
            card.save(out, "JPEG", quality=quality, optimize=True)
            if out.tell() <= MAX_IMAGE:
                return out.getvalue()
    except Exception:  # noqa: BLE001 - a broken or huge picture: the card shows its kind instead
        return None
    return None


def _call(cfg: dict, method: str, path: str, body=None, limit: int | None = None) -> bytes:
    return net.call(method, cfg["url"] + path, net.auth_headers(cfg), body, 60, limit=limit)[1]


def _keep(root: Path, ident: str, data: bytes) -> str:
    """The picture chats show, kept where a helper can put it on the ticket. Not in git, never a secret."""
    if not re.fullmatch(r"f_[a-z0-9]+", ident) or data[:2] not in (b"\xff\xd8", b"\x89P"):
        raise ValueError("not a file id and a picture")  # both came from the server
    folder = root / ".orch" / "run" / "previews"
    folder.mkdir(parents=True, exist_ok=True)
    ext = "jpg" if data[:2] == b"\xff\xd8" else "png"
    for old in (folder / f"{ident}.jpg", folder / f"{ident}.png"):
        old.unlink(missing_ok=True)
    path = folder / f"{ident}.{ext}"
    path.write_bytes(data)
    kept = sorted(folder.glob("f_*.*"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in kept[KEEP:]:
        old.unlink(missing_ok=True)
    return str(path.relative_to(root))


def send(
    root: Path, cfg: dict, ident: str, path: Path, raw: bytes, mode: str | None, text: str | None
) -> dict:
    """Make and upload the preview of a file that is shared already. Never raises: when it does not
    work, the link keeps its private card. {"on", "title"?, "file"?, "why"?}"""
    kind = kind_of(path)
    if kind is None:
        return {"on": False, "why": "This kind of file has no preview."}
    body: dict = {"kind": kind, **({"text": text} if text else {})}
    made = None
    try:
        if kind in ("photo", "picture") or mode == "page":
            q = "?mosaic=1" if mode == "pixelate" else ""
            frame = json.loads(_call(cfg, "GET", f"/v1/preview-frame{q}", limit=2 * 1024 * 1024))
            made = picture(raw, mode, base64.b64decode(frame["png"]))
            if made is None and mode:  # asked for by name: say it instead of showing something else
                return {"on": False, "why": "This computer can't make that preview picture."}
            if made:
                body["image"] = base64.b64encode(made).decode()
                body["look"] = frame["look"]  # refused when the name was hidden meanwhile
        r = json.loads(_call(cfg, "PUT", f"/v1/files/{ident}/preview", body))
        out = {"on": True, "kind": kind, "title": str(r.get("title") or "")}
    except Refused as e:
        old = getattr(e, "status", None) in (404, 405)
        return {"on": False, "why": OLD_SERVER if old else str(e)}
    except (ValueError, AttributeError):
        return {"on": False, "why": OLD_SERVER}
    except Exception:  # noqa: BLE001 - the link must still reach the person: only it holds the key
        return {"on": False, "why": "The preview could not be made."}
    try:
        if made is None:  # the server drew the card: fetch it, so there is always a picture to look at
            made = _call(cfg, "GET", f"/f/{ident}/card.png", limit=2 * 1024 * 1024)
        out["file"] = _keep(root, ident, made)
    except Exception:  # noqa: BLE001
        pass  # the preview is up; only the local copy is missing
    return out
