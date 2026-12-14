"""One context item file: read, write, send and receive (contracts/addons/context/README.md, orch.context/1).

An item is `.orch/addons/context/<id>.md`: a small header between two `---` lines, then the text as Markdown.
The header is a YAML subset (one field per line, free text as JSON strings, lists of ids in brackets), so YAML
readers show it too. Fields this version does not know are kept as written. Replays
contracts/vectors/context-item-v1.json (tests/test_item_vectors.py)."""

from __future__ import annotations

import hashlib
import json
import re

SCHEMA = "orch.context/1"
TEXT_MAX = 256 * 1024  # bytes of the text after the header

# known fields, in the order orch writes them; unknown fields follow in their own order
ORDER = (
    "id",
    "kind",
    "title",
    "from",
    "sent_at",
    "source",
    "source_id",
    "added_at",
    "added_by",
    "tickets",
    "proposed",
    "choice",
    "choice_by",
    "choice_at",
    "via",
    "via_from",
    "via_name",
    "via_message",
    "via_item",
)
TEXT_FIELDS = ("title", "from", "source", "source_id", "via_name")  # always written as JSON strings
LISTS = ("tickets", "proposed")
# fields that mean something only in this workspace: never sent, and dropped from a received file
LOCAL = (
    "tickets",
    "proposed",
    "choice",
    "choice_by",
    "choice_at",
    "via",
    "via_from",
    "via_name",
    "via_message",
    "via_item",
)

_NAME = re.compile(r"[a-z][a-z0-9_]{0,31}")
_ID = re.compile(r"cx_[a-z0-9]{10}")
_LIST = re.compile(r"\[\s*([A-Za-z0-9_]+(\s*,\s*[A-Za-z0-9_]+)*)?\s*\]")


class Unreadable(Exception):
    """The file is not an item this version can read; `reason` is one word (no_header, duplicate_key, ...)."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class Item:
    """A read item: `header` (values as JSON types), `raw` (each field as written) and `text`."""

    __slots__ = ("header", "raw", "text")

    def __init__(self, header: dict, raw: dict, text: str):
        self.header, self.raw, self.text = header, raw, text

    def local_free(self) -> Item:
        """The item without the fields that never leave this workspace."""
        return Item(
            {k: v for k, v in self.header.items() if k not in LOCAL},
            {k: v for k, v in self.raw.items() if k not in LOCAL},
            self.text,
        )


def parse(data: str) -> Item:
    """File text -> Item. A BOM is ignored, CRLF reads as LF. Raises Unreadable."""
    data = data.removeprefix("﻿")
    data = data.replace("\r\n", "\n")
    if not data.startswith("---\n"):
        raise Unreadable("no_header")
    end = data.find("\n---\n", 3)
    if end >= 0:
        text = data[end + 5 :]
    elif data.endswith("\n---"):
        end, text = len(data) - 4, ""
    else:
        raise Unreadable("no_header")
    header: dict = {}
    raw: dict = {}
    for line in data[4:end].split("\n") if end > 4 else []:
        if ": " not in line and not line.endswith(":"):
            raise Unreadable("bad_line")
        name, _, value = line.partition(":")
        value = value.strip()
        if not _NAME.fullmatch(name):
            raise Unreadable("bad_key")
        if name in header:
            raise Unreadable("duplicate_key")
        raw[name] = value
        header[name] = _value(name, value)
    if len(text.encode("utf-8")) > TEXT_MAX:
        raise Unreadable("text_too_long")
    return Item(header, raw, text)


def _value(name: str, value: str):
    if value.startswith('"'):
        try:
            got = json.loads(value)
        except ValueError:
            raise Unreadable("bad_string") from None
        if not isinstance(got, str):
            raise Unreadable("bad_string")
        return got
    if name in LISTS:
        if not _LIST.fullmatch(value):
            raise Unreadable("bad_list")
        return [v.strip() for v in value[1:-1].split(",") if v.strip()]
    return value


def write(item: Item) -> str:
    """Item -> the file text orch writes: known fields in ORDER, free text as JSON strings, lists only when not
    empty, then unknown fields exactly as they were written."""
    lines = []
    for name in ORDER:
        if name not in item.header:
            continue
        value = item.header[name]
        if name in LISTS:
            if value:
                lines.append(f"{name}: [{', '.join(value)}]")
        elif name in TEXT_FIELDS:
            lines.append(f"{name}: {json.dumps(value, ensure_ascii=False)}")
        else:
            lines.append(f"{name}: {value}")
    lines += [f"{name}: {item.raw[name]}" for name in item.raw if name not in ORDER]
    return "---\n" + "\n".join(lines) + "\n---\n" + item.text


def to_send(data: str, *, message_id: str, sender: str, to: str, chat: str, created_at: str, blob: str):
    """An item file -> (the file that leaves, the one v2 file message that carries it). `blob` is the relay blob
    id of the uploaded file. The item's own files go as further attachments (added by the caller)."""
    item = parse(data)
    out = write(item.local_free())
    raw = out.encode("utf-8")
    message = {
        "schema": "orch.msg/2",
        "id": message_id,
        "from": sender,
        "to": to,
        "chat": chat,
        "created_at": created_at,
        "kind": "message",
        "subtype": "file",
        "summary": item.header["title"],
        "attachments": [
            {
                "kind": "file",
                "id": blob,
                "name": f"{item.header['id']}.md",
                "mime": "text/markdown",
                "size": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
            }
        ],
        "body": {"context": {"schema": SCHEMA, "item": item.header["id"], "kind": item.header["kind"]}},
    }
    return out, message


def received(message: dict, data: str, *, new_id: str, now: str, via_name: str, stored=()):
    """A received v2 message and the text of its first attachment -> the new local item file, "duplicate", or
    None when it is not an item (it then stays a normal file message in Chat). `stored` holds
    (via_message, via_from, via_item) of the items already here. Inbound is data: the choice is always open."""
    ctx = (message.get("body") or {}).get("context")
    files = message.get("attachments") or []
    if not isinstance(ctx, dict) or ctx.get("schema") != SCHEMA or not files:
        return None
    sent_id = ctx.get("item")
    if not isinstance(sent_id, str) or not _ID.fullmatch(sent_id) or files[0].get("name") != f"{sent_id}.md":
        return None
    if hashlib.sha256(data.encode("utf-8")).hexdigest() != files[0].get("sha256"):
        return None
    try:
        item = parse(data)
    except Unreadable:
        return None
    if item.header.get("id") != sent_id:
        return None
    for via_message, via_from, via_item in stored:
        if via_message == message["id"] or (via_from, via_item) == (message["from"], sent_id):
            return "duplicate"
    item = item.local_free()
    item.header.update(
        {
            "id": new_id,
            "added_at": now,
            "added_by": "orch",
            "choice": "open",
            "via": "workspace",
            "via_from": message["from"],
            "via_name": via_name,
            "via_message": message["id"],
            "via_item": sent_id,
        }
    )
    return write(item)
