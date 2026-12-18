"""A new Anthropic API key credit takes its monthly dollar limit from the Anthropic Console (ORCH-4316).

Only when a person adds a credit with no limit, the provider is anthropic and an Anthropic Admin API key is saved
in the workspace key store as `anthropic-admin` (typed by a person, or handed out by the relay admin). Two read-only
calls, one budget of a few seconds:

1. `GET /v1/models` with the NEW key: its answer header `anthropic-workspace-id` names the key's workspace (no
   tokens are spent).
2. `GET /v1/organizations/spend_limits` with the admin key (beta `spend-limit-reads-2026-09-26`, an early-access
   preview for Console organizations): that workspace's own monthly limit, in cents.

Only the workspace's own monthly row counts: never the organization's limit or Anthropic's usage-tier cap (the
admin key may belong to another organization, and an organization-wide cap is no budget for one key). Anything
odd (no row, an empty, zero or non-whole amount, not USD, a refusal, a timeout) gives no limit and a short reason
word; the credit is still added. Keys go only into request headers: never into a URL, an answer, a log or the
history. Redirects are not followed.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

ADMIN_KEY = "anthropic-admin"  # the key-store name of the Anthropic Admin API key
ADMIN_PREFIX = "sk-ant-admin"
BASE = "https://api.anthropic.com"
BASE_ENV = "ORCH_ANTHROPIC_API_BASE"  # tests point it at a fake server on this computer
VERSION = "2026-10-21"
BETA = "spend-limit-reads-2026-09-26"
BUDGET = 5.0  # seconds for both calls together
MAX_PAGES = 20

# Why no limit was taken: a short word for the history line and the --json answer.
REASONS = {
    "found": "",
    "no-admin-key": "no Admin API key is saved",
    "key-refused": "Anthropic refused the new API key",
    "admin-key-refused": "Anthropic refused the Admin API key",
    "no-access": "the organization cannot read its Console limits with the Admin API yet",
    "no-limit": "its Console workspace has no monthly limit",
    "odd-limit": "its Console limit could not be used here",
    "unreachable": "Anthropic could not be reached",
}


@dataclass
class Result:
    limit: float | None  # dollars a month, or None
    reason: str  # a key of REASONS


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):  # a redirect would carry the key elsewhere: stop there
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _base() -> str | None:
    """The API address: Anthropic's, or (tests) an http address on this computer. Anything else: None, so the keys
    never go to another host."""
    raw = (os.environ.get(BASE_ENV) or "").strip().rstrip("/")
    if not raw or raw == BASE:
        return BASE
    u = urllib.parse.urlsplit(raw)
    if u.scheme == "http" and u.hostname in ("127.0.0.1", "localhost", "::1") and not u.path:
        return raw
    return None


def _stored(root: Path):
    from orch import keystore
    from orch.errors import Refused

    try:
        return keystore.get_value(root, ADMIN_KEY)
    except (Refused, OSError):
        return None
    except Exception:  # noqa: BLE001 - an optional lookup never stops a credit from being added
        return None


def admin_key(root: Path) -> str | None:
    """The saved Admin API key, or None when there is none or it does not look like one."""
    v = _stored(root)
    if not isinstance(v, str) or not v.startswith(ADMIN_PREFIX) or any(c.isspace() for c in v):
        return None
    return v


class _Stop(Exception):
    def __init__(self, reason: str):
        self.reason = reason


def _get(url: str, headers: dict, deadline: float, refused: str, denied: str = "no-access"):
    """(headers, parsed json) of one GET, or _Stop with the reason: `refused` for 401, `denied` for 400/403/404.
    The deadline holds for the whole answer, not only for each read."""
    left = deadline - time.monotonic()
    if left <= 0:
        raise _Stop("unreachable")
    req = urllib.request.Request(url, headers={**headers, "anthropic-version": VERSION}, method="GET")
    try:
        with _OPENER.open(req, timeout=left) as r:
            hdrs = r.headers
            body = b""
            while len(body) < 2 * 1024 * 1024:
                if time.monotonic() > deadline:
                    raise _Stop("unreachable")
                chunk = r.read(64 * 1024)
                if not chunk:
                    break
                body += chunk
    except urllib.error.HTTPError as e:
        if e.code == 401:
            raise _Stop(refused) from None
        if e.code in (400, 403, 404):
            raise _Stop(denied) from None
        raise _Stop("unreachable") from None
    except (urllib.error.URLError, OSError, ValueError):
        raise _Stop("unreachable") from None
    try:
        data = json.loads(body or b"{}")
    except ValueError:
        raise _Stop("unreachable") from None
    return hdrs, data


def _dollars(row: dict) -> float | None:
    amount = row.get("amount")
    if not isinstance(amount, str) or not amount.isdigit() or not amount.isascii():
        return None
    cents = int(amount)
    if cents <= 0 or row.get("currency") != "USD" or row.get("is_enabled", True) is not True:
        return None
    return cents / 100


def read(root: Path, key: str) -> Result:
    """The monthly limit of the Console workspace the new `key` belongs to. Never raises for an outside reason."""
    admin = admin_key(root)
    if admin is None:
        return Result(None, "no-admin-key")
    base = _base()
    if base is None:
        return Result(None, "unreachable")
    deadline = time.monotonic() + BUDGET
    try:
        hdrs, _ = _get(
            f"{base}/v1/models?limit=1", {"x-api-key": key}, deadline, "key-refused", "key-refused"
        )
        ws = (hdrs.get("anthropic-workspace-id") or "").strip()
        if not ws.startswith("wrkspc_"):
            return Result(None, "no-limit")
        q = {"scope_type[]": "workspace", "workspace_id": ws, "limit": "100"}
        page = None
        for _ in range(MAX_PAGES):
            params = {**q, **({"page": page} if page else {})}
            url = f"{base}/v1/organizations/spend_limits?{urllib.parse.urlencode(params)}"
            _, data = _get(url, {"x-api-key": admin, "anthropic-beta": BETA}, deadline, "admin-key-refused")
            rows = data.get("data") if isinstance(data, dict) else None
            for row in rows if isinstance(rows, list) else []:
                if not isinstance(row, dict) or row.get("period") != "monthly":
                    continue
                scope = row.get("scope")
                if not isinstance(scope, dict) or scope.get("type") != "workspace":
                    continue
                if scope.get("workspace_id") != ws:
                    continue
                dollars = _dollars(row)
                return Result(dollars, "found" if dollars else "no-limit")
            page = data.get("next_page") if isinstance(data, dict) else None
            if not isinstance(page, str) or not page:
                break
    except _Stop as s:
        return Result(None, s.reason)
    return Result(None, "no-limit")


def note(result: Result, label: str) -> str | None:
    """One plain line for the person, or None (no admin key saved: nothing changes, nothing said)."""
    if result.reason == "no-admin-key":
        return None
    if result.limit is not None:
        return (
            f"Monthly limit ${result.limit:g}, taken from the Anthropic Console: the limit of the key's workspace "
            "(every key in that workspace shares it)."
        )
    return (
        f"No monthly limit was taken from the Anthropic Console: {REASONS.get(result.reason, result.reason)}. "
        f"Set one with: orch usage limit \"{label}\" '$100'"
    )
