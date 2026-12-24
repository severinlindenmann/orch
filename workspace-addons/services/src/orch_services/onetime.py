"""One-time sign-in secrets in service log lines (e2e r12 finding 17, ORCH-4160).

The core secret scan lets a one-time sign-in token pass on purpose (it is gone in minutes, and evidence quotes such
links), so a service that logs the mails it would send (a sign-in code and a `?signin=` link) showed both on the
Services page, in Open log and in `orch services log`. A log line is read by a person or a screenshot long before the
code runs out, so here they are hidden too, after the core scan:

- a code after a code word on the same line (`your code for Trip 2026: 123456`, `Dein Code: 123456`, `A belépési
  kódod: 123456`, `PIN 4711`, `otp_code: K7P-2QX9`, `Your code:123456`, `{"code":123456}`, `123 456`,
  `1234-5678`), a code before one (`123456 is your sign-in code`) and a code alone (also in tags) within two lines
  after one that names one, or on the first two lines read, whose line before is not known (fail closed): 4 to 10
  digits, or 6 to 16 letters and digits with a digit and a letter in them. decode, unicode, postcode and the like
  are no code words;
- a sign-in-like name=value (`signin=`, `token=`, `otp_code=`, `k=`, `launch_token=`, `magic=`...): in a link
  always, elsewhere when the value has a digit (`code=ECONNREFUSED` stays);
- in a link, with or without its scheme (`GET /a/?s=...`): any other parameter value or fragment that looks random
  (16+ characters with a digit), and a path piece that looks random (24+ letters and digits mixed, or 32+ hex);
- anywhere, a word of 32+ letters and digits mixed or hex (a token in JSON or a header).

Every pattern is linear (possessive runs, one start per run). Hiding more than needed (a date in a link, a commit
hash, an error number after a code word) is accepted: the full log file stays on disk for the person who needs it."""

from __future__ import annotations

import re

MASK = "••••••"
CONTEXT = 20  # lines read before a shown window, so a code alone on its first line still has its `Your code:`

# a word that names a one-time code, in the languages helpers' services mail in (Anmeldecode, passcode, kód,
# otp_code...); words that only end in "code" (decode, unicode, exit code, error code) are no code word
_NOT_CODE = (
    r"(?:de|en|un|re|trans|uni|bar|op|post|zip|qr|source|byte|machine|pseudo|status|exit|error|return|response"
    r"|http|vs|unicode|morse|area|country|dial|color|colour|char|key|scan|short|hash)"
)
_CODE_WORD = (
    rf"(?:\b(?!{_NOT_CODE}code\b)[^\W\d]*?(?:code|codes|kód|kódod|kódja|kod|kodu|kodem|koden|código|codice)\b"
    r"|\b(?:pin|otp|totp|tan|passwort|kennwort|jelszó|contraseña|clave|password|einmal-passwort|einmalpasswort"
    r"|one-time password|temporary password|login token|verification|bestätigung)\b)"
)
_CODE_WORD_RX = re.compile(_CODE_WORD, re.IGNORECASE)
# a code: 4-10 digits (also 123 456 / 123-456 / 1234 5678 / 1234-5678), or 6-16 letters and digits (dashes inside)
# with a digit and a letter; before it no word, dot, slash or dash. A colon only right after a letter or after a
# name in quotes, as compact JSON writes it, also with escaped quotes (JSON logged inside a string):
# `code:424242`, `{"code":424242}`, `{\\"code\\":424242}`, not 10.0.0.1:8080 (ORCH-5538)
_CODE = (
    r"(?:(?<![\w.:/-])|(?<=[^\W\d]:)|(?<=\w[\"']:)|(?<=\w\\[\"']:))"
    r"(?:\d{3}[ -]\d{3}(?![\d])|\d{4}[ -]\d{4}(?![\d])|\d{4,10}"
    r"|(?=[A-Za-z0-9-]*\d)(?=[A-Za-z0-9-]*[A-Za-z])[A-Za-z0-9][A-Za-z0-9-]{4,14}[A-Za-z0-9])"
    r"(?![\w:/-]|\.\w)"
)
_CODE_RX = re.compile(_CODE)
_CODE_BEFORE_RX = re.compile(_CODE + r"(?=[^\n]{0,40}?" + _CODE_WORD + ")", re.IGNORECASE)
_TAGS = r"(?:\s*<[^<>\n]{0,40}>)*\s*"
_LONE_CODE_RX = re.compile(_TAGS + _CODE + r"\.?" + _TAGS)
# a long random word anywhere (a token in JSON, a header, a log line): 32+ hex, or 32+ letters and digits mixed
_LONG_TOKEN_RX = re.compile(r"(?<![A-Za-z0-9_~-])[A-Za-z0-9_~-]{32,}+(?![A-Za-z0-9_~-])")

# a sign-in-like parameter name (also inside a longer name: otp_code, verification_code)
_PARAM_NAMES = (
    "signin|sign_in|sign-in|login|token|code|otp|pin|k|key|launch|magic|magic_link|auth|ticket|session|sid|nonce"
    "|verify|verification|confirm|reset|invite|secret"
)
_PARAM_RX = re.compile(rf"(?i)(?<![\w.-])([\w-]{{0,30}}?(?:{_PARAM_NAMES}))=([^\s&#\"'<>]++)")
# a link with or without its scheme (`GET /a/travel/?signin=...`): one start per run, possessive (linear)
_URL_RX = re.compile(r"(?i)(?<![a-z0-9+.-])[a-z][a-z0-9+.-]*+://[^\s\"'<>]++|(?<![\w.:/~-])/[^\s\"'<>]++")
_ANY_PARAM_RX = re.compile(r"([?&#;][^=&#?;\s]*+=)([^\s&#;\"'<>]++)")
_FRAGMENT_RX = re.compile(r"#([A-Za-z0-9_~.%+/=-]{16,})$")
_PATH_PIECE_RX = re.compile(r"(?<=/)[A-Za-z0-9_~-]{24,}+(?=[/?#]|$)")


def _random(v: str) -> bool:
    return len(v) >= 16 and any(c.isdigit() for c in v)


def _token_like(v: str) -> bool:
    if re.fullmatch(r"[0-9a-fA-F]{32,}", v):
        return True
    return any(c.isdigit() for c in v) and any(c.isalpha() for c in v)


_PLAIN_VALUES = frozenset(["true", "false", "yes", "no", "on", "off", "none", "null", "nil"])


def _param(m: re.Match) -> str:
    """A sign-in-like name=value is hidden by its name. Outside a link only these stay: a value under 4 long
    (`exit code=0`), a yes/no word (`verify=false`) and an error constant after a code name (`code=ECONNREFUSED`);
    `token=abcdefghijklmnop` is hidden (security review)."""
    in_link = m.start() > 0 and m.string[m.start() - 1] in "?&#;"
    name, v = m.group(1), m.group(2)
    if not in_link:
        if len(v) < 4 or v.lower() in _PLAIN_VALUES:
            return m.group(0)
        if name.lower() in ("code", "error_code", "err_code", "exit_code", "status_code") and re.fullmatch(
            r"E[A-Z0-9_]{2,30}", v
        ):
            return m.group(0)
    return f"{name}={MASK}"


def _url(m: re.Match) -> str:
    url = m.group(0)
    url = _ANY_PARAM_RX.sub(lambda p: p.group(1) + (MASK if _random(p.group(2)) else p.group(2)), url)
    url = _FRAGMENT_RX.sub(lambda f: "#" + (MASK if _random(f.group(1)) else f.group(1)), url)
    return _PATH_PIECE_RX.sub(lambda p: MASK if _token_like(p.group(0)) else p.group(0), url)


def hide_line(line: str, after_code_word: bool = False) -> str:
    """The line with one-time sign-in codes and link tokens shown as ••••••. after_code_word: a line before
    named a code (`Your code:`), so a code alone on this line is one."""
    if after_code_word and _LONE_CODE_RX.fullmatch(line):
        return MASK
    out = _PARAM_RX.sub(_param, line)
    out = _URL_RX.sub(_url, out)
    out = _LONG_TOKEN_RX.sub(lambda t: MASK if _token_like(t.group(0)) else t.group(0), out)
    first = _CODE_WORD_RX.search(out)
    if not first:
        return out
    # on the whole line, so the look-behind sees the letter before `code:424242`
    spans = [m.span() for m in _CODE_BEFORE_RX.finditer(out) if m.end() <= first.start()]
    spans += [m.span() for m in _CODE_RX.finditer(out, first.end())]
    for a, b in sorted(spans, reverse=True):
        out = out[:a] + MASK + out[b:]
    return out


def hide_lines(lines: list[str]) -> list[str]:
    """Every line through hide_line; a code alone on a line counts within the two lines that follow a line naming
    a code (`Your code:`, then `Hallo`, then the code; blank lines do not count), and as the first line read,
    whose line before is not known (fail closed)."""
    out, left = [], 2  # fail closed: before the first line read, a `Your code:` may have been cut off
    for ln in lines:
        out.append(hide_line(ln, left > 0))
        if ln.strip():
            left = 2 if _CODE_WORD_RX.search(ln) else left - 1
    return out
