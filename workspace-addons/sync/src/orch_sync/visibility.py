"""Unauthenticated visibility probe: network failures never imply privacy.

Every address form a person can type (https://host/o/r, ssh://[user@]host[:port]/o/r, user@host:o/r) is read as
the https address of the same repository. github.com is asked through its API first; when that cannot answer
(rate limit, other host, network), an anonymous `git ls-remote` of the https address decides: it only succeeds
for a repository anyone can read. A probe that answers wrongly can only answer "public" too often (the person
is asked once more), never "not public" for a public repository it could read."""

import re
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HOST = re.compile(
    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+"
)
SEGMENT = re.compile(r"[A-Za-z0-9._~-]{1,100}")
SCP = re.compile(r"(?:[A-Za-z0-9._-]+@)?([^/:@\s]+):(?!//)([^\s]+)")


def https_form(url):
    """(host, [path segments]) of a typed address, or None when it names no repository on a network host."""
    if not isinstance(url, str) or not url or any(c.isspace() for c in url):
        return None
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme in ("https", "ssh", "git+ssh", "ssh+git"):
        try:
            host = parsed.hostname
        except ValueError:
            return None
        path = parsed.path
    elif "://" not in url and (m := SCP.fullmatch(url)):
        host, path = m.group(1), m.group(2)
    else:
        return None
    if not host or not HOST.fullmatch(host):
        return None
    parts = path.strip("/").removesuffix(".git").split("/")
    if len(parts) < 2 or not all(SEGMENT.fullmatch(p) and p not in (".", "..") for p in parts):
        return None
    return host.lower(), parts


def _github_api(parts):
    """'public', 'unknown' (404: private or missing) or None (no answer: rate limit, error, network)."""
    address = "https://api.github.com/repos/" + "/".join(urllib.parse.quote(p, safe="") for p in parts)
    try:
        with urllib.request.urlopen(
            urllib.request.Request(address, headers={"User-Agent": "orch-sync"}), timeout=5
        ) as response:
            return "public" if response.status == 200 else None
    except urllib.error.HTTPError as e:
        return "unknown" if e.code == 404 else None  # 403/429: rate limited, ask git instead
    except (urllib.error.URLError, TimeoutError, OSError):
        return None


def _anonymous_read(address):
    """True when `git ls-remote` of the https address succeeds with no credential helper, no prompt and no key
    (repo.git's rules for a typed address)."""
    from . import repo

    try:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ".orch").mkdir()
            repo.git(root, "init", "-q")
            repo.git(root, "ls-remote", address, "HEAD", timeout=10)
            return True
    except (ValueError, OSError, repo.Refused):
        return False


def remote_visibility(url):
    target = https_form(url)
    if target is None:
        return "unknown"
    host, parts = target
    if host == "github.com" and len(parts) == 2:
        answer = _github_api(parts)
        if answer is not None:
            return answer
    return "public" if _anonymous_read(f"https://{host}/{'/'.join(parts)}.git") else "unknown"
