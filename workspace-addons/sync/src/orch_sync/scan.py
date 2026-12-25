"""Secret scan for what the sync add-on would commit or accept (git step 2, design D5). Pure: bytes + path in,
findings out, no git and no files. The caller feeds the FULL bytes of each blob (`git cat-file -p`), never a diff.

`scan_words` adds orch's own check of the words (orch.secretscan) for what is about to leave this computer.

A finding with needs_click=False stops the whole step. A finding with needs_click=True ("can't check": an
archive or a file that is neither text nor a known media type) is held until a person clicks Allow once for that
file hash. Findings never contain the matched text.
"""

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass

# name -> pattern. Run on the raw bytes (also with NUL bytes removed, which exposes UTF-16 text).
PATTERNS = {
    "orp-token": rb"(?<![A-Za-z0-9_])orp_[A-Za-z0-9_-]{20,}",
    "orn-token": rb"(?<![A-Za-z0-9_])orn_[A-Za-z0-9_-]{20,}",
    "orcc-code": rb"(?<![A-Za-z0-9_])orcc_[A-Za-z0-9_-]{20,}",  # the relay's one-time connect code (ORCH-4461)
    "private-key": rb"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----",
    "github-token": rb"(?<![A-Za-z0-9_])(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})",
    "api-key": rb"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{20,}",
    "aws-key": rb"(?<![A-Za-z0-9])(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Za-z0-9])",
    # Slack bot, user, app-level (xapp-), refresh (xoxe-, xoxe.xoxp-) and client (xoxc-) tokens, as orch.secretscan
    "slack-token": rb"(?<![A-Za-z0-9])(?:xox[abceprs]|xoxe\.xox[bp]|xapp)-[A-Za-z0-9-]{10,}",
    # R5.2, the same forms as the core's secret scan (orch.secretscan): Stripe live and webhook keys, Google API
    # keys, GitLab personal tokens, JWTs (one start per run of their characters, possessive parts)
    "stripe-key": rb"(?<![A-Za-z0-9])(?:sk|rk)_live_[A-Za-z0-9]{16,}|(?<![A-Za-z0-9])whsec_[A-Za-z0-9]{24,}",
    "google-key": rb"(?<![A-Za-z0-9])AIza[0-9A-Za-z_-]{35}",
    "gitlab-token": rb"(?<![A-Za-z0-9])glpat-[A-Za-z0-9_-]{16,}",
    "jwt": rb"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{10,}+\.[A-Za-z0-9_-]{10,}+\.[A-Za-z0-9_-]{5,}",
}
TICKET_PATTERNS = {"token-field": rb'"token"\s*:\s*"'}  # any ticket JSON

NEVER_DIRS = {"me", "secrets", "chat", "run", "inbox", "addons", "harness"}
_NAME_RE = re.compile(
    r"^(\.env.*|.*\.(pem|key|p8|p12|pfx|kdbx)|id_rsa.*|id_ed25519.*|credentials.*)$", re.IGNORECASE
)
_ARCHIVE_EXT = (".zip", ".tar", ".tgz", ".gz", ".bz2", ".xz", ".7z", ".rar", ".jar", ".war", ".apk")
_ARCHIVE_MAGIC = (
    b"PK\x03\x04",
    b"PK\x05\x06",
    b"\x1f\x8b",
    b"7z\xbc\xaf\x27\x1c",
    b"Rar!\x1a\x07",
    b"BZh",
    b"\xfd7zXZ\x00",
)
_MEDIA_MAGIC = (
    b"\x89PNG\r\n\x1a\n",
    b"\xff\xd8\xff",
    b"GIF87a",
    b"GIF89a",
    b"OggS",
    b"ID3",
    b"\x1a\x45\xdf\xa3",
)
# a signature inside a "picture" means something is hidden in it (PDFs can carry compressed text: always a click).
# Fable B15: whole headers, not 3 bytes that random compressed media contains about once per 16 MB.
_EMBEDDED = re.compile(
    # gzip: deflate + a flag byte with the reserved bits clear; XFL and OS are not checked (decoders ignore them)
    rb"\x1f\x8b\x08[\x00-\x1f]"
    rb"|BZh[1-9]1AY&SY"  # bzip2: level and the first block's magic
    rb"|PK\x03\x04[\x0a-\x3f]\x00|PK\x05\x06"  # zip: plausible version needed / end of directory
    rb"|7z\xbc\xaf\x27\x1c|Rar!\x1a\x07|\xfd7zXZ\x00"
)
_TICKET_RE = re.compile(r"^tickets/t_[a-z0-9]{6,16}\.json$")


def _outside_pixels(data):
    """A PNG without its proven Huffman-coded pixel runs (orch.pngpixels): a header searched inside compressed
    pixels matches by chance (#2702). Anything the proof can't cover (a stored block, data after IEND, another
    format) is searched whole."""
    from orch import pngpixels

    return pngpixels.label_view(data) or data if data.startswith(pngpixels.MAGIC) else data


@dataclass(frozen=True)
class Finding:
    path: str
    code: str  # "path" | "secret" | "cannot-check"
    rule: str
    needs_click: bool = False
    sha256: str = ""  # cannot-check only: the hash the click approves


def _is_media(data):
    return (
        data.startswith(_MEDIA_MAGIC)
        or (data[:4] == b"RIFF" and data[8:12] in (b"WEBP", b"WAVE", b"AVI "))
        or data[4:8] == b"ftyp"
    )


def _is_text(data):
    if b"\x00" in data[:8192] and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return False
    try:
        data.decode("utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8")
        return True
    except UnicodeDecodeError:
        return False


_IGNORABLE = {0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x3164, 0xFFA0}
_IGNORABLE_RANGES = ((0x180B, 0x180F), (0xFE00, 0xFE0F), (0xE0100, 0xE01EF), (0xFFF0, 0xFFF8))


def _ignorable(c):
    o = ord(c)
    return (
        unicodedata.category(c) == "Cf" or o in _IGNORABLE or any(a <= o <= b for a, b in _IGNORABLE_RANGES)
    )


def norm_segment(seg):
    """The one form every path comparison uses: NFKC, default-ignorable code points (zero-width etc.) removed,
    casefolded. macOS/Windows are case-insensitive and Unicode-normalizing, so `Secrets`, `se\u200bcrets` and
    an NFD spelling all name the same folder there."""
    seg = "".join(c for c in unicodedata.normalize("NFKC", seg) if not _ignorable(c))
    return unicodedata.normalize("NFKC", seg.casefold())


def norm_path(path):
    """Normalized segments (list), or None when the path is unsafe: absolute, backslash, drive letter, empty,
    '.' or '..' segment (also after normalization), a segment ending in a dot or space, a ':', or a control character."""
    if (
        not path
        or path.startswith(("/", "\\"))
        or "\\" in path
        or ":" in path
        or any(unicodedata.category(c) in ("Cc", "Zl", "Zp") for c in path)
    ):
        return None
    raw = path.split("/")
    parts = [norm_segment(p) for p in raw]
    # Windows drops a trailing dot or space: `me./x` would land in `me/` there
    if any(p in ("", ".", "..") or p[-1] in ". " for p in parts + raw):
        return None
    return parts


def scan_path(path):
    """Path rules only. Findings for a path that must never be synced."""
    parts = norm_path(path)
    if parts is None:
        return [Finding(path, "path", "unsafe-path")]
    out = []
    if parts[0] in NEVER_DIRS:
        out.append(Finding(path, "path", "never-synced-folder"))
    if any(_NAME_RE.match(p) for p in parts):
        out.append(Finding(path, "path", "secret-file-name"))
    return out


class _Pairs(list):
    """A JSON object kept as its list of (key, value) pairs, repeated keys included."""


def _json_hits(data, is_ticket):
    """Rule names found in the PARSED strings (keys and values) of a JSON file. Not parseable = no extra hits
    (the byte scan above already ran). Iterative walk, no recursion."""
    try:
        doc = json.loads(data, object_pairs_hook=_Pairs)
    except Exception:  # noqa: BLE001 - includes RecursionError on absurd nesting
        return set()
    hits, stack = set(), [doc]
    while stack:
        v = stack.pop()
        if isinstance(v, _Pairs):  # every pair, so a repeated key cannot hide the first value
            for k, x in v:
                if is_ticket and isinstance(x, str) and norm_segment(k) == "token":
                    hits.add("token-field")
                stack.append(k)
                stack.append(x)
        elif isinstance(v, list):
            stack.extend(v)
        elif isinstance(v, str):
            raw = v.encode("utf-8", "replace")
            hits |= {n for n, pat in PATTERNS.items() if re.search(pat, raw)}
    return hits


def scan_blob(path, data):
    """All findings for one blob: path rules, token forms in the full bytes, archives and unreadable files."""
    out = scan_path(path)
    haystacks = [data] + ([data.replace(b"\x00", b"")] if b"\x00" in data else [])
    pats = dict(PATTERNS)
    parts = norm_path(path)
    if parts is not None and _TICKET_RE.match("/".join(parts)):
        pats.update(TICKET_PATTERNS)
    hits = {name for name in pats if any(re.search(pats[name], h) for h in haystacks)}
    is_ticket = parts is not None and _TICKET_RE.match("/".join(parts))
    if is_ticket or path.lower().endswith(".json"):
        hits |= _json_hits(data, is_ticket)  # \u escapes hide tokens from the byte patterns
    out += [Finding(path, "secret", name) for name in sorted(hits)]
    low = path.lower()
    archive = low.endswith(_ARCHIVE_EXT) or data.startswith(_ARCHIVE_MAGIC) or data[257:262] == b"ustar"
    why = "archive" if archive else None
    if not why and data.startswith(b"%PDF-"):
        why = "pdf"
    elif not why and _is_media(data) and _EMBEDDED.search(_outside_pixels(data), 8):
        why = "media-with-archive"
    elif not why and not (_is_media(data) or _is_text(data)):
        why = "unknown-format"
    if why:
        out.append(Finding(path, "cannot-check", why, True, hashlib.sha256(data).hexdigest()))
    return out


def _strings(data):
    """Every key and string value of a parsed JSON file, repeated keys included; None when it is not JSON. A
    value under a name that only ever holds a secret comes as `name: value`, so it is read as that."""
    from orch import secretscan

    try:
        stack = [("", json.loads(data, object_pairs_hook=_Pairs))]
    except Exception:  # noqa: BLE001 - includes RecursionError: then the file is read as text
        return None
    out = []
    while stack:
        name, v = stack.pop()
        if isinstance(v, _Pairs):
            for k, x in reversed(v):
                stack.extend(((k, x), ("", k)))
        elif isinstance(v, list):
            stack.extend((name, x) for x in reversed(v))
        elif isinstance(v, str):
            out.append(f"{name}: {v}" if name and secretscan._strong_name(name) else v)
    return out


_WORD_HITS = {}  # (path, text hash) -> kinds: every pass looks at every ticket again


def _word_kinds(path, text):
    key = path, hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()
    if key not in _WORD_HITS:
        from orch import secretscan

        found = secretscan.find(
            text,
            None,
            shape=True,
            code=secretscan.is_code(path),
            markup=secretscan.is_markup(path),
            style=secretscan.is_style(path),
        )
        if len(_WORD_HITS) >= 20_000:
            _WORD_HITS.clear()
        _WORD_HITS[key] = tuple(sorted({f["kind"] for f in found}))
    return _WORD_HITS[key]


def scan_words(path, data, sent=None):
    """What orch's own secret check finds in a text file and the short patterns above do not: password lines,
    web addresses with a login, Bearer tokens (ORCH-5832). A ticket file is read string by string. `sent`: the
    bytes the other copy already has at this path; what is in there left this computer before and counts no
    more (of a ticket each string by itself, of any other file only the whole, unchanged file)."""
    if data == sent or not _is_text(data):
        return []
    parts = norm_path(path)
    ticket = parts is not None and bool(_TICKET_RE.match("/".join(parts)))
    strings = _strings(data) if ticket or path.lower().endswith(".json") else None
    texts = []
    if strings is None or not ticket:  # the file as it is written
        texts.append(data.decode("utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"))
    if strings is not None:  # and as it reads: JSON escapes hide a line's start from the raw text
        old = set(_strings(sent) or ()) if ticket and sent else set()
        texts.append("\n".join(s for s in strings if s not in old))
    kinds = sorted({kind for text in texts for kind in _word_kinds(path, text)})
    return [Finding(path, "secret", kind) for kind in kinds]


def blocking(findings, allowed_hashes=()):
    """The findings that stop the step: everything except cannot-check ones whose hash a person allowed."""
    return [f for f in findings if not (f.needs_click and f.sha256 in set(allowed_hashes))]
