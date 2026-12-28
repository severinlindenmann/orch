"""The messages of network reach, exactly as contracts/reach.md says (ORCH-5232): shape, addresses, sealing.

Used on both sides: the workspace and the computer in the customer's network. No files, no network."""

from __future__ import annotations

import datetime
import functools
import ipaddress
import json
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from orch import p256seal as mc
from orch.errors import Refused

LABEL = "orch-reach-seal-v1"
LIFE_MS = 120_000
SLACK_MS = 30_000
DAY_MS = 86_400_000
ALLOW_MS = 7 * DAY_MS
MOST_ADDRESSES = 50  # of an ok, and of a computer's list
OUT_MOST = 1024**2
Bad = mc.Bad

_NAME = re.compile(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*")


# ------------------------------------------------------------------ addresses: one spelling


def is_number(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return True


def split_address(a: str) -> tuple[str, int]:
    host, _, port = a.rpartition(":")
    return host, int(port)


def address_ok(a: Any) -> bool:
    """Is this an address in its one spelling (contract §2)?"""
    if not fits("address", a):
        return False
    host = split_address(a)[0]
    if host.startswith("["):
        try:
            ip = ipaddress.IPv6Address(host[1:-1])
        except ValueError:
            return False
        return ip.ipv4_mapped is None and f"[{ip.compressed}]" == host
    if re.fullmatch(r"[0-9.]+", host):
        return is_number(host)
    return _NAME.fullmatch(host) is not None


def address(text: str) -> str:
    """What a person typed, in the one spelling; Refused says what is wrong."""
    a = text.strip().lower()
    host, sep, port = a.rpartition(":")
    if sep and host.startswith("[") and host.endswith("]"):
        try:
            host = f"[{ipaddress.IPv6Address(host[1:-1]).compressed}]"
        except ValueError:
            pass
    a = f"{host.rstrip('.')}:{port}"
    if not sep or not address_ok(a):
        raise Refused(
            f"'{text[:80]}' is not an address. Give one computer and one port, like db.intern:5432 (no * and no range)."
        )
    return a


def addresses(texts: Iterable[str]) -> list[str]:
    out = list(dict.fromkeys(address(t) for t in texts))
    if not 1 <= len(out) <= MOST_ADDRESSES:
        raise Refused(f"Give 1 to {MOST_ADDRESSES} addresses.")
    return out


# ------------------------------------------------------------------ dates


def today(now_ms: int) -> datetime.date:
    return datetime.datetime.fromtimestamp(now_ms / 1000, datetime.UTC).date()


def end_date(text: str, start: datetime.date, now_ms: int) -> str:
    """An end date a person typed: not past, and at most 12 months after `start`."""
    try:
        d = datetime.date.fromisoformat(text.strip())
    except ValueError:
        raise Refused(f"'{text[:40]}' is not a date. Write it like 2027-06-30.") from None
    if d < today(now_ms):
        raise Refused(f"{d} is past. Give a day that is still to come.")
    try:
        last = start.replace(year=start.year + 1)
    except ValueError:  # 29 February
        last = start.replace(year=start.year + 1, day=28)
    if d > last:
        raise Refused(f"{d} is more than 12 months after {start}. The latest day is {last}.")
    return d.isoformat()


def over(date: str, now_ms: int) -> bool:
    """A date counts until its end, UTC."""
    return today(now_ms) > datetime.date.fromisoformat(date)


# ------------------------------------------------------------------ the shapes


@functools.cache
def _check(name: str):
    from jsonschema import Draft202012Validator, FormatChecker

    doc = json.loads(Path(__file__).with_name("reach.schema.json").read_text(encoding="utf-8"))
    return Draft202012Validator(
        {"$defs": doc["$defs"], "$ref": f"#/$defs/{name}"}, format_checker=FormatChecker()
    )


def fits(name: str, doc: Any) -> bool:
    return _check(name).is_valid(doc)


def run_body_ok(b: Any) -> bool:
    if not fits("run_body", b) or not all(address_ok(a) for a in b["args"]["addresses"]):
        return False
    try:
        datetime.date.fromisoformat(b["ok"]["until"])
        size = len(b["args"]["command"].encode("utf-8"))
    except ValueError:
        return False
    return size <= 8192 and "\0" not in b["args"]["command"]


# ------------------------------------------------------------------ sealing


def info(direction: str, mid: str, frm: str, to: str, action: str) -> bytes:
    return mc.seal_info(direction, mid, frm, to, action, LABEL)


def seal(pub: bytes, about: bytes, body: dict, data: bytes = b"") -> bytes:
    return mc.seal(pub, about, body, data)


def open_sealed(keys: Iterable, about: bytes, sealed: bytes) -> tuple[dict, bytes]:
    """With the first of these private keys that opens it."""
    for k in keys:
        try:
            pt = mc.open_sealed(k, about, sealed)
        except Bad:
            continue
        return mc.unframe(pt)
    raise Bad("does_not_open")


def result_frame(body: dict, data: bytes) -> tuple[bytes, bytes, list[tuple[str, bytes]]]:
    """(standard output, error output, files) of an opened result, or Bad."""
    if not fits("result_body", body):
        raise Bad("bad_field", "result")
    sizes = [body["out_bytes"], body["err_bytes"], *(f["bytes"] for f in body["files"])]
    if sum(sizes) != len(data):
        raise Bad("bad_frame", "sizes")
    parts, at = [], 0
    for n in sizes:
        parts.append(data[at : at + n])
        at += n
    return parts[0], parts[1], [(f["name"], p) for f, p in zip(body["files"], parts[2:], strict=True)]
