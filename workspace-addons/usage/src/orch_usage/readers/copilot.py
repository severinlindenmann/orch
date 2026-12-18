"""Subscription use reader for GitHub Copilot (ORCH-4398). Read only.

GitHub has no documented endpoint for a person's Copilot use. The one Copilot's own editors read is
`GET /copilot_internal/user`: `quota_snapshots` (premium_interactions, chat, completions: `percent_remaining`,
`unlimited`, `entitlement`) and `quota_reset_date`; a free plan answers `limited_user_quotas` (left) and
`monthly_quotas` (the size) with `limited_user_reset_date`. It is asked through GitHub's command line tool
(`gh api`), which keeps the sign-in: this reader never sees a token. The login name is used once for a stable key
(a hash) and dropped.

Because the endpoint is undocumented, every answer Usage does not know becomes status "not-readable" with plain
words, never an exception and never a guess: a reader error never blocks a start. `read()` answers None only when
the tool is missing.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from datetime import UTC, datetime

from . import SubscriptionUse, Window

ENV = "ORCH_USAGE_GH"  # path of GitHub's command line tool (tests, unusual installs)
TIMEOUT = 10
PATH = "/copilot_internal/user"
PLANS = {
    "free": "Free",
    "individual": "Pro",
    "individual_pro": "Pro+",
    "business": "Business",
    "enterprise": "Enterprise",
}
_QUOTAS = ("premium_interactions", "chat", "completions")  # the first limited one is the plan's bar
NOT_SIGNED_IN = "GitHub's command line tool is not signed in. Sign in to it, then look again."
NO_COPILOT = "This GitHub account has no Copilot plan."
NOT_READ = "GitHub did not answer with Copilot's use. Try again later."
UNKNOWN = "GitHub answered in a form Usage does not know: Copilot's use is not readable now."


def command() -> str | None:
    explicit = os.environ.get(ENV)
    if explicit:
        return explicit if os.path.isfile(explicit) and os.access(explicit, os.X_OK) else None
    return shutil.which("gh")


def key_of(login: str) -> str:
    return "g_" + hashlib.sha256(("copilot:" + login.strip().lower()).encode("utf-8")).hexdigest()[:16]


def label_of(plan) -> str:
    words = PLANS.get(str(plan or "").strip().lower())
    return f"GitHub Copilot {words}" if words else "GitHub Copilot"


def _num(v) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _reset(data: dict, *names: str) -> str | None:
    """The month's reset as UTC ISO; the plain date means midnight UTC."""
    for n in names:
        v = data.get(n)
        if not isinstance(v, str) or not v:
            continue
        try:
            t = datetime.fromisoformat(v)
        except ValueError:
            continue
        t = t if t.tzinfo else t.replace(tzinfo=UTC)
        return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return None


def _month(data: dict) -> Window | None:
    """The plan's monthly bar: the first limited quota's percent used."""
    snaps = data.get("quota_snapshots")
    if isinstance(snaps, dict):
        for q in _QUOTAS:
            s = snaps.get(q)
            if not isinstance(s, dict) or s.get("unlimited") is True:
                continue
            left = _num(s.get("percent_remaining"))
            if left is None:
                size, rest = _num(s.get("entitlement")), _num(s.get("remaining"))
                left = 100.0 * rest / size if size and rest is not None else None
            if left is not None:
                used = max(0.0, min(100.0 - left, 100.0))
                return Window(
                    pct=round(used, 1), resets_at=_reset(data, "quota_reset_date_utc", "quota_reset_date")
                )
    left, size = data.get("limited_user_quotas"), data.get("monthly_quotas")
    if isinstance(left, dict) and isinstance(size, dict):
        worst = None
        for q in ("chat", "completions"):
            rest, full = _num(left.get(q)), _num(size.get(q))
            if rest is None or not full:
                continue
            used = max(0.0, min(100.0 * (full - rest) / full, 100.0))
            worst = used if worst is None else max(worst, used)
        if worst is not None:
            return Window(pct=round(worst, 1), resets_at=_reset(data, "limited_user_reset_date"))
    return None


def parse(data) -> SubscriptionUse:
    """GitHub's answer as one SubscriptionUse; status "not-readable" with plain words when it is not known."""
    login = data.get("login") if isinstance(data, dict) else None
    key = key_of(login) if isinstance(login, str) and login.strip() else "g_unknown"
    out = SubscriptionUse(key=key, label="GitHub Copilot", slot=0, fetched_at=_now())
    if not isinstance(data, dict):
        out.status, out.note = "not-readable", UNKNOWN
        return out
    out.label = label_of(data.get("copilot_plan") or data.get("access_type_sku"))
    month = _month(data)
    if month is None:
        unlimited = isinstance(data.get("quota_snapshots"), dict) and all(
            isinstance(s, dict) and s.get("unlimited") is True for s in data["quota_snapshots"].values()
        )
        if unlimited and data["quota_snapshots"]:
            out.windows = {"month": Window(pct=0.0, resets_at=_reset(data, "quota_reset_date"))}
            out.note = "No monthly limit on this plan."
            return out
        out.status, out.note = "not-readable", UNKNOWN
        return out
    out.windows = {"month": month}
    return out


def read(timeout: float = TIMEOUT) -> SubscriptionUse | None:
    cmd = command()
    if not cmd:
        return None
    blank = SubscriptionUse(key="g_unknown", label="GitHub Copilot", slot=0, fetched_at=_now())
    blank.status = "not-readable"
    try:
        p = subprocess.run([cmd, "api", PATH], capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        blank.note = NOT_READ
        return blank
    if p.returncode != 0:
        err = (p.stderr or "") + (p.stdout or "")
        if "auth login" in err or "not logged" in err.lower() or "HTTP 401" in err:
            blank.note = NOT_SIGNED_IN
        elif "HTTP 404" in err or "HTTP 403" in err:
            blank.note = NO_COPILOT
        else:
            blank.note = NOT_READ
        return blank
    try:
        data = json.loads(p.stdout)
    except ValueError:
        blank.note = UNKNOWN
        return blank
    return parse(data)
