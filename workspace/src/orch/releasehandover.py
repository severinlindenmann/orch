"""Server installs by another workspace (issue #5758, ORCH-6977): the release keeper holds no server key.

With github.release_deploy_by the deploy card asks whether that workspace should install; on a person's yes
one text goes to it over the relay (`orch relay send`). With github.release_server_health the keeper reads
what each server runs from its public health page (`ok <build commit>`), so it asks nothing that is done
already and knows when the install it asked for arrived. No ssh, and nothing here changes a server."""

from __future__ import annotations

import http.client
import re
import urllib.request

# the health answer of relay and publish: "ok", then the short commit the program was built from
ANSWER_RE = re.compile(r"^ok ([0-9a-f]{7,40})(?![0-9A-Za-z])")
BY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")  # the other workspace's name: one word
URL_RE = re.compile(r"^https://[A-Za-z0-9.-]{1,253}(:\d{1,5})?(/[A-Za-z0-9_./-]{0,200})?$")
TIMEOUT_S = 10
READ_MAX = 200


def health_urls(spec: str | None) -> dict[str, str]:
    """{server: url} from "relay=https://a/health,publish=https://b/health"; a wrong pair is left out."""
    out = {}
    for item in (spec or "").split(","):
        part, _, url = item.strip().partition("=")
        if part and URL_RE.match(url):
            out[part] = url
    return out


def read_commit(url: str) -> str | None:
    """The commit the server at `url` says it runs; None when it does not answer or names none."""
    try:
        with urllib.request.urlopen(url, timeout=TIMEOUT_S) as r:  # noqa: S310 - https only (URL_RE)
            text = r.read(READ_MAX).decode("ascii", "replace")
    except (OSError, ValueError, http.client.HTTPException):
        return None
    m = ANSWER_RE.match(text.strip())
    return m[1] if m else None


def message(dep: dict, role: str, repo: str, health: dict[str, str]) -> tuple[str, str]:
    """(text, summary) of the install request for a deploy the owner said yes to."""
    n, what, sha = dep["n"], dep["what"], str(dep.get("sha") or "")
    lines = [
        f"Please install the {what} server of release {n} on production. The owner said yes on {role}.",
        f"Release commit: {sha[:12]} ({repo}).",
    ]
    for part, p in (dep.get("prep") or {}).items():
        if p.get("ready"):
            lines.append(f"{part}: program orch-{part} of CI run {p.get('run')}, sha256 {p.get('sha256')}.")
        else:
            lines.append(f"{part}: no program fetched here ({p.get('why') or 'unknown'}): take it from CI.")
        if p.get("needs"):
            lines.append(f"{part}, look at: {'; '.join(p['needs'])}.")
        if url := health.get(part):
            built = str(p.get("commit") or sha)[:8]
            lines.append(f"{part}, when done {url} answers: ok {built}")
    lines.append("Back up each program and its database first. Never install over a newer build.")
    lines.append("No tests on production.")
    return "\n".join(lines), f"Install the {what} server of release {n}; the owner said yes."
