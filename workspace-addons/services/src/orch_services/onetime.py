"""One-time sign-in secrets in service log lines (e2e r12 finding 17, ORCH-4160).

The core secret scan lets a one-time sign-in token pass on purpose (it is gone in minutes, and evidence quotes such
links), so a service that logs the mails it would send (a sign-in code and a `?signin=` link) showed both on the
Services page, in Open log and in `orch services log`. A log line is read by a person or a screenshot long before the
code runs out, so here they are hidden too, after the core scan:

- a code after a code word on the same line (`your code for Trip 2026: 123456`, `Dein Code: 123456`, `A belépési
  kódod: 123456`, `PIN 4711`, `OTP: K7P-2QX9`), a code before one (`123456 is your sign-in code`) and a code alone on
  the line after a line that names one (`Your code:` then `123456`): 4 to 8 digits, or 6 to 12 letters and digits
  with a digit in them;
- in a link: the value of a sign-in-like parameter (`signin=`, `token=`, `code=`, `otp=`, `k=`, `launch_token=`,
  `magic=`...), any other parameter value or fragment that looks random (16+ characters with a digit), and a path
  piece that looks random (24+ characters with a letter and a digit, or 32+ hex).

Hiding more than needed (a year after a code word, a commit hash in a link) is accepted: the full log file stays on
disk for the person who needs it."""

from __future__ import annotations

import re

MASK = "••••••"
CONTEXT = 20  # lines read before a shown window, so a code alone on its first line still has its `Your code:`

# a word that names a one-time code, in the languages helpers' services mail in (Anmeldecode, passcode, kód...)
_CODE_WORD = (
    r"(?:\b[^\W\d_]*(?:code|codes|kód|kódod|kódja|kod|koden|código|codice)\b"
    r"|\b(?:pin|otp|totp|tan|one-time password|einmalpasswort|verification|bestätigung)\b)"
)
_CODE_WORD_RX = re.compile(_CODE_WORD, re.IGNORECASE)
# a code: 4-8 digits, or 6-12 letters and digits (dashes inside) with at least one digit and one letter
_CODE = r"(?<![\w.:/-])(?:\d{4,8}|(?=[A-Za-z0-9-]*\d)(?=[A-Za-z0-9-]*[A-Za-z])[A-Za-z0-9][A-Za-z0-9-]{4,10}[A-Za-z0-9])(?![\w.:/-]|\.\w)"
_CODE_RX = re.compile(_CODE)
_CODE_BEFORE_RX = re.compile(_CODE + r"(?=[^\n]{0,40}?" + _CODE_WORD + ")", re.IGNORECASE)
_LONE_CODE_RX = re.compile(r"\s*" + _CODE + r"\s*\.?")

# a sign-in-like parameter name: its value is hidden whatever it looks like
_PARAM_NAMES = (
    "signin|sign_in|sign-in|login|login_token|token|access_token|id_token|refresh_token|code|otp|pin|k|key|launch"
    "|launch_token|magic|magic_link|auth|ticket|session|sid|nonce|verify|verification|confirm|reset|invite|secret"
)
_PARAM_RX = re.compile(rf"(?i)(?:(?<=[?&#;])|(?<![\w.-]))({_PARAM_NAMES})=([^\s&#\"'<>]+)")
_URL_RX = re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://[^\s\"'<>]+")
_ANY_PARAM_RX = re.compile(r"([?&#;][^=&#?\s]*=)([^\s&#\"'<>]+)")
_FRAGMENT_RX = re.compile(r"#([A-Za-z0-9_~.%+/=-]{16,})$")
_PATH_PIECE_RX = re.compile(r"(?<=/)[A-Za-z0-9_~-]{24,}(?=[/?#]|$)")


def _random(v: str) -> bool:
    return len(v) >= 16 and any(c.isdigit() for c in v)


def _path_random(v: str) -> bool:
    if re.fullmatch(r"[0-9a-fA-F]{32,}", v):
        return True
    return any(c.isdigit() for c in v) and any(c.isalpha() for c in v)


def _param(m: re.Match) -> str:
    """A sign-in-like name=value: in a link always hidden; elsewhere when the value is 4+ long (exit code=0 stays)."""
    in_link = m.start() > 0 and m.string[m.start() - 1] in "?&#;"
    if not in_link and len(m.group(2)) < 4:
        return m.group(0)
    return f"{m.group(1)}={MASK}"


def _url(m: re.Match) -> str:
    url = m.group(0)
    url = _ANY_PARAM_RX.sub(lambda p: p.group(1) + (MASK if _random(p.group(2)) else p.group(2)), url)
    url = _FRAGMENT_RX.sub(lambda f: "#" + (MASK if _random(f.group(1)) else f.group(1)), url)
    return _PATH_PIECE_RX.sub(lambda p: MASK if _path_random(p.group(0)) else p.group(0), url)


def hide_line(line: str, after_code_word: bool = False) -> str:
    """The line with one-time sign-in codes and link tokens shown as ••••••. after_code_word: the line before
    named a code and ended there (`Your code:`), so a code alone on this line is one."""
    if after_code_word and _LONE_CODE_RX.fullmatch(line):
        return MASK
    out = _PARAM_RX.sub(_param, line)
    out = _URL_RX.sub(_url, out)
    first = _CODE_WORD_RX.search(out)
    if first:
        head, tail = out[: first.end()], out[first.end() :]
        out = _CODE_BEFORE_RX.sub(MASK, head) + _CODE_RX.sub(MASK, tail)
    return out


def _names_code_at_end(line: str) -> bool:
    """Does the line name a code and stop there (`Your code:`, `Dein Code für Trip:`)?"""
    s = line.rstrip()
    return bool(s) and s.endswith(":") and _CODE_WORD_RX.search(s) is not None


def hide_lines(lines: list[str]) -> list[str]:
    """Every line through hide_line; a code alone on a line counts after a line that names one (blank lines between
    are skipped), and as the first line read, whose line before is not known."""
    out, named = [], True  # fail closed: before the first line read, a `Your code:` may have been cut off
    for ln in lines:
        out.append(hide_line(ln, named))
        if ln.strip():
            named = _names_code_at_end(ln)
    return out
