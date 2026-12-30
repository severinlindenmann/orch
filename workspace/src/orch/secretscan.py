"""One secret scanner for text: the token patterns, key=value pairs, flag values and the values of this
workspace's own stored keys. `orch secret scan` and the phone view's redact/file scan all use it, so there
is one list. A finding names a kind and a line, never the matched text."""

from __future__ import annotations

import bisect
import functools
import re
import sys
import unicodedata
from pathlib import Path

from orch.errors import Refused

MAX_BYTES = 1_000_000

_RX = [
    re.compile(
        r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----.*?(-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----|\Z)",
        re.S,
    ),  # PEM and PGP (PRIVATE KEY BLOCK)
    re.compile(
        r"\b(?:orn|orcc|orp|ora|ors|whk|opk|apv|odt)_[A-Za-z0-9_-]{16,}"
    ),  # ors_: a signing key (signkey.py); odt_: dashboard login token (ORCH-1035); orcc_: a connect code
    # Stripe webhook secret, Twilio API key SID (ORCH-3724). A distinctive prefix also counts glued after `_`
    # (MY_ghp_..., ORCH-3724): `(?<![A-Za-z0-9])` instead of \b, which `_` defeats
    re.compile(
        r"\b(?:sk|pk|rk)[-_](?:live|test|proj|ant)?[-_]?[A-Za-z0-9_-]{16,}"
        r"|(?<![A-Za-z0-9])whsec_[A-Za-z0-9]{24,}|(?<![A-Za-z0-9])SK[0-9a-f]{32}(?![A-Za-z0-9])"
    ),
    re.compile(
        r"(?<![A-Za-z0-9])(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}|(?<![A-Za-z0-9])github_pat_[A-Za-z0-9_]{20,}"
        r"|(?<![A-Za-z0-9])ghs_\d++_eyJ[A-Za-z0-9_-]{10,}+(?:\.[A-Za-z0-9_-]++)*+"
    ),  # the last one: an app's token since 2 Oct 2026, ghs_<app number>_<JWT>
    # Slack: bot, user, app-level (xapp-), refresh (xoxe-, xoxe.xoxp-) and client (xoxc-) tokens
    re.compile(
        r"(?<![A-Za-z0-9])glpat-[A-Za-z0-9_-]{16,}"
        r"|(?<![A-Za-z0-9])(?:xox[abceprs]|xoxe\.xox[bp]|xapp)-[A-Za-z0-9-]{10,}"
    ),
    re.compile(r"(?<![A-Za-z0-9])(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    # JWT: one start per run of its characters (`-` is one of them but no word character: a \b start after
    # every `-` made "eyJ-eyJ-..." quadratic), the parts possessive
    re.compile(r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{10,}+\.[A-Za-z0-9_-]{10,}+\.[A-Za-z0-9_-]{5,}"),
    re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{12,}"),
    # Google API key, Hugging Face, npm, PyPI, SendGrid, DigitalOcean
    re.compile(
        r"(?<![A-Za-z0-9])AIza[0-9A-Za-z_-]{35}|(?<![A-Za-z0-9])hf_[A-Za-z0-9]{30,}"
        r"|(?<![A-Za-z0-9])npm_[A-Za-z0-9]{36}"
    ),
    re.compile(r"\bpypi-AgE[A-Za-z0-9_-]{50,}|\bSG\.[\w-]{22}\.[\w-]{43}|\bdop_v1_[a-f0-9]{64}"),
    re.compile(r"\bdapi[a-f0-9]{32}(?:-\d+)?\b"),  # Databricks personal access token (ORCH-2795)
    # user:password@ in any URL (postgres://u:p@db, https://bob:pw@git...): one start per scheme run, the user
    # part possessive and without `:`, the password part stops at the last `@` before the path (linear)
    re.compile(r"(?i)(?<![\w+.-])[a-z][a-z0-9+.-]*+://[^\s/?#@:]*+:[^\s/?#]*@"),
    # webhook path tokens: Slack /services/T../B../x, Discord /api/webhooks/<id>/<token>, Telegram /bot<id>:x
    re.compile(
        r"(?<=/services/)T\w++/B\w++/\w++|(?<=/api/webhooks/)\d++/[\w-]++|(?<![\w-])bot\d++:[\w-]{20,}"
    ),
]

KINDS = [
    "private-key", "orch-token", "api-key", "github-token", "gitlab-or-slack-token", "aws-key", "jwt",
    "bearer-token", "api-token", "api-token", "api-token", "password-in-url", "webhook-token",
]  # fmt: skip
assert len(KINDS) == len(_RX)
PATTERNS = list(zip(KINDS, _RX, strict=True))  # (kind, compiled pattern)

WORDS = {  # how a kind reads in the refusal sentence
    "private-key": "a private key",
    "orch-token": "an orch token",
    "api-key": "an API key",
    "github-token": "a GitHub token",
    "gitlab-or-slack-token": "a GitLab or Slack token",
    "aws-key": "an AWS key",
    "jwt": "a login token",
    "bearer-token": "a login token",
    "api-token": "an API token",
    "password-in-url": "a password in a web address",
    "webhook-token": "a webhook address",
    "secret-value": "a password or secret value",
    "stored-key": "one of this workspace's stored keys",
    "keys-unreadable": "text orch could not compare with your saved keys",
}


def too_large(n: int) -> bool:
    return n > MAX_BYTES


# a line that is only a label and its colon (`password:`, `- secret:`, `"token":`), the value on the next line
_BULLET = re.compile(r"\A[-*+][ \t]++")
_LABEL_LINE = re.compile(r"[ \t]*+(?:[-*+>][ \t]++)?+[\"'`]?+[\w.-]++[\"'`]?+[ \t]*+:[ \t\r]*+")


NOTE_SKIPPED = "Couldn't read your saved keys, so this check skipped them. Every other secret check ran."
_noted = False


NOTE_MARK = Path(".orch") / "local" / "keys-note"  # gitignored (local/): the day and reason last said


def _note_due(root: Path | None, why: str) -> bool:
    """False when this workspace was already told today, for this reason, by an earlier command: an agent
    that writes twenty tickets reads the note once, not twenty times (ORCH-2207). Without a workspace
    folder to remember it in, it is due."""
    if root is None:
        return True
    import datetime
    import hashlib

    mark = f"{datetime.date.today().isoformat()} {hashlib.sha256(why.encode()).hexdigest()[:16]}"
    f = Path(root) / NOTE_MARK
    try:
        if not (Path(root) / ".orch").is_dir() or f.parent.is_symlink() or f.is_symlink():
            return True
        if f.is_file():
            with f.open("rb") as source:
                previous = source.read(128)
            if previous.strip() == mark.encode("utf-8"):
                return False
        f.parent.mkdir(exist_ok=True)
        f.write_text(mark + "\n", encoding="utf-8")
    except OSError:
        pass
    return True


def note_skipped(root: Path | None = None) -> None:
    """The visible note when a write or send skipped the stored-key comparison: on stderr (a CLI user sees it
    next to the result, and --json on stdout stays clean), with the reason and its way out (R8.4), once per
    process and at most once a day per workspace and reason; every time in the debug log. Never silent."""
    global _noted
    if not _noted:
        _noted = True
        why = keys_unreadable_reason(root)
        if _note_due(root, why):
            print(f"{NOTE_SKIPPED}\nWhy: {why}", file=sys.stderr)
    try:
        from orch import diag

        diag.log("secretscan.stored_keys_unreadable", "warn", root=root)
    except Exception:  # noqa: BLE001 - the note on stderr already reached the user
        pass


def stored_keys_readable(root: Path) -> bool:
    from orch import phone_results

    return phone_results.value_hider(root) is not None


def keys_unreadable_reason(root: Path | None) -> str:
    """Why the saved keys of `root` cannot be read, in the core's own words (e.g. "this folder's saved keys
    still belong to <old folder> ... run orch workspace move-here"), for a refusal that would otherwise only
    say "secret". Never a value: the reasons are orch's refusals, which name no key value."""
    try:
        from orch import keystore

        keystore.all_needles(root)
    except Exception as e:  # noqa: BLE001 - only to say why; the caller stays refused either way
        text = " ".join(str(e).split()).removeprefix("Refused: ")[:1000]
        if text:
            return text
    return "orch could not read them just now. Try again in a moment."


def unreadable_refusal(root: Path | None) -> str:
    why = keys_unreadable_reason(root)
    return f"orch could not compare the text with your saved keys, so it stays refused: {why}"


# ORCH-2499: a file of program code (publish, relay file sends) is full of `name: value` pairs whose value is
# code, not a secret: `fn mac(secret: &[u8])`, `pub sync_token: String,`, `let token = make_token(&s);`,
# `let secret = std::env::var("APP_SECRET")`, `def check(token: str)`. In such a file a secret name counts
# only when its value is a literal: a quoted text (not empty), or a bare word that looks like a secret (long,
# letters and digits mixed). A type, a call, a path or another identifier is no secret. Every token pattern,
# the spaced and flag values and the stored-key check stay as they are; files that are not code (config,
# .env, YAML, TOML, JSON, Markdown, shell) and the phone view keep the full `name: value` rule.
CODE_SUFFIXES = frozenset(
    ".rs .py .pyi .ts .tsx .mts .cts .js .jsx .mjs .cjs .go .swift .kt .kts .java .scala .c .h .cc .cpp"
    " .hpp .cs .rb .php .dart .lua .ex .exs .zig .vue .svelte".split()
)
_STR = r"(?:[rRbBuUfF]{1,2}|[@$])?#*+([\"'`])"  # a string's start: prefix (r b f u @ $), Rust's r#, quote
_STR_START = re.compile(_STR)
_OPENERS = re.compile(r"[\s(\[{]*+")
_IDENT = re.compile(r"[A-Za-z_$][\w$]*+")
_CODE_NEXT = re.compile(r"\s*+(?:[(<\[.]|::|\?\.|->|!\()")  # a call, a generic, an index, a path
_BARE = re.compile(r"[A-Za-z0-9+/=_~-]++")
_DIGIT_RUNS = re.compile(r"\d+")
_TYPED_VALUE = re.compile(r"[^,;)=\n]*?(?<![=!<>:+*/%&|^-])=(?![=>])")  # the `=` after a type, before , ; )
_QUOTED = re.compile(_STR + r"((?:(?!\1)[^\\\n]|\\.)*+)")
_WRAP = re.compile(r"(?:(?:[A-Za-z_]\w*+::)*+(?:from|new)|Some|String|str|bytes|Secret\w*+)\s*+\(\s*+&?")
_FALLBACK = re.compile(r"(?:\?\?|\|\||\bor\b|\bunwrap_or\()\s*+&?" + _STR + r"(?!\1)")
_EMPTY_END = re.compile(r"[ \t]*+(?:[,;)\]}:]|\Z|#|//)")
# a secret name whose value is on the next line: `let token =` / `token: (` (rustfmt, black)
_DANGLING = re.compile(r"(?<![\w.-])([\w.-]++)\s*+(?:=>|:=|[?+]?=|:)[\s(\[{\\]*+\Z")
_MAX_HEADS = 50  # secret names on one line looked at one by one; more and the line counts as a hit


def is_code(name: str | None) -> bool:
    """Is a file, by its name, program code (CODE_SUFFIXES)?"""
    return bool(name) and Path(str(name)).suffix.lower() in CODE_SUFFIXES


# ORCH-3206: a web page holds program code in its script tags. `if (e.key === 'Escape') close()` passes in
# app.js but was refused inside a <script> of index.html, read as text. In a page (MARKUP_SUFFIXES) the text
# between an inline <script> (no src, a JavaScript type or none) and its </script> is read as a code file
# is; everything else of the page (attributes, comments, JSON and template scripts) keeps the text rule.
# Only a closed script counts: a window that cuts one keeps the text rule there (fail closed).
MARKUP_SUFFIXES = frozenset(".html .htm .xhtml".split())
_SCRIPT_OPEN = re.compile(r"<script\b((?:[^>\"']|\"[^\"]*+\"|'[^']*+')*+)>", re.I)
_SCRIPT_CLOSE = re.compile(r"</script(?=[\s/>])[^>]*+>", re.I)  # as a browser closes it: `</script x>` too
# what is no script element even with `<script` in it: a comment, the text of a raw text element, a CDATA
_NOT_SCRIPT = re.compile(
    r"<!--.*?(?:-->|\Z)|<!\[CDATA\[.*?(?:\]\]>|\Z)"
    r"|<(textarea|title|xmp|noscript|style|iframe|noembed|noframes|plaintext)\b.*?(?:</\1\s*+>|\Z)",
    re.I | re.S,
)
# one attribute of a tag: a name, then maybe `=` and a value (quoted or bare); or a lone `/`
_ATTR = re.compile(r"""\s*+(?:([^\s"'>/=]++)(?:\s*+=\s*+(?:"([^"]*+)"|'([^']*+)'|([^\s"'=<>`]++)))?+|/)""")
_JS_TYPES = frozenset(
    "text/javascript application/javascript application/x-javascript text/ecmascript application/ecmascript"
    " module text/jsx text/babel".split()
)


def is_markup(name: str | None) -> bool:
    """Is a file, by its name, a web page whose script tags hold program code (MARKUP_SUFFIXES)?"""
    return bool(name) and Path(str(name)).suffix.lower() in MARKUP_SUFFIXES


# ORCH-3452: a style sheet's selectors read as `name: value` under the text rule: `.session-dock-b:focus`,
# `.session-state>:not(.chip)`, `[data-key=device-link]` refused the master CSS (components.css, widgets.css).
# In a style sheet (STYLE_SUFFIXES) the selector before each `{` is read as code (a secret name counts only
# with a literal); every declaration (`--api-token: hunter2;`), comment and unfinished piece keeps the text
# rule. Only the first window of a file is split, like a page's scripts (a later one may start inside a
# comment).
STYLE_SUFFIXES = frozenset(".css .scss .less".split())
# a declaration in front of a `{` (a missing `;` before a nested rule): a space after `:`, a custom property
# or SCSS/LESS variable with `:`, or a secret name standing first (not after `.`, `#`, `>`, `]`, ...) before
# a `:`
_DECL_IN_SELECTOR = re.compile(r":\s|(?:--|[$@])[\w-]+\s*+:")
_INTERPOLATION = re.compile(r"\{[^{};\n]{0,200}+\}")  # SCSS `#{...}`: one line, no braces or `;`
_BARE_NAME = re.compile(r"(?<![\w.#\]\)>+~*&:|-])([A-Za-z_][\w-]*+)\s*+:")


def _declaration_like(piece: str) -> bool:
    from orch import phone_view

    return _DECL_IN_SELECTOR.search(piece) is not None or any(
        phone_view.secret_name(m.group(1)) for m in _BARE_NAME.finditer(piece)
    )


def is_style(name: str | None) -> bool:
    """Is a file, by its name, a style sheet whose selectors are read as code (STYLE_SUFFIXES)?"""
    return bool(name) and Path(str(name)).suffix.lower() in STYLE_SUFFIXES


def _style_spans(text: str) -> list[tuple[int, int]]:
    """[start, end) of every selector of a style sheet: the text before a `{`, from the last `{`, `}` or `;`,
    without its comments (`/* */`, and `//` to the line end as in SCSS and LESS, never `://`). A quote runs to
    its quote or the line end. Text that never reaches a `{`, or reads like a declaration, is no selector."""
    spans: list[tuple[int, int]] = []
    pend: list[tuple[int, int]] = []
    i, n, start = 0, len(text), 0
    while i < n:
        c = text[i]
        if c == "/" and text.startswith(("/*", "//"), i) and (text[i + 1] == "*" or text[i - 1 : i] != ":"):
            end = text.find("*/", i + 2) if text[i + 1] == "*" else text.find("\n", i)
            end = n if end < 0 else end + (2 if text[i + 1] == "*" else 0)
            if i > start:
                pend.append((start, i))
            i = start = end
            continue
        if c in "\"'":
            j = i + 1
            while j < n and text[j] not in (c, "\n"):
                j += 2 if text[j] == "\\" else 1
            i = j + 1
            continue
        if c == "{" and text[i - 1 : i] == "#" and (m := _INTERPOLATION.match(text, i)) is not None:
            i = m.end()  # SCSS `#{$x}`: no rule; it stays in the piece, read by _declaration_like
            continue
        if c == "{":
            pend.append((start, i + 1))
            # `--api-token: hunter2` with no `;` before a nested rule keeps the text rule (_declaration_like)
            if not any(_declaration_like(text[a:b]) for a, b in pend):
                spans += [(a, b) for a, b in pend if text[a:b].strip()]
            pend, start = [], i + 1
        elif c in "};":
            pend, start = [], i + 1
        i += 1
    return spans


def style_parts(lines: list[str]) -> dict[int, list[tuple[str, bool]]]:
    """For each line (from 1) of a style sheet that holds a selector: its pieces in order, (text, is_code). A
    selector is a code piece, a declaration or a comment is a text piece (_style_spans)."""
    return _line_pieces(lines, _style_spans("\n".join(lines)))


def _js_script(attrs: str) -> bool:
    """Do a script tag's attributes say its text is JavaScript run by the page (inline, no src)?"""
    seen: dict[str, str] = {}
    pos = 0
    while pos < len(attrs.rstrip()):
        m = _ATTR.match(attrs, pos)
        if m is None or m.end() == pos:
            return False  # attributes a browser may read otherwise: the text rule stays (fail closed)
        pos = m.end()
        if m.group(1) is None:
            continue
        attr = m.group(1).lower()
        if attr in seen and attr in ("src", "type"):
            return False  # a second src or type: ambiguous
        seen[attr] = next((g for g in m.groups()[1:] if g is not None), "")
    if "src" in seen:
        return False
    kind = seen.get("type", "").strip().lower()
    return not kind or kind.split(";", 1)[0].strip() in _JS_TYPES


def script_parts(lines: list[str]) -> dict[int, list[tuple[str, bool]]]:
    """For each line (from 1) that holds text of an inline JavaScript <script> of a web page: its pieces in
    order, (text, is_code). A line wholly inside a script is one code piece; a line with a tag on it is cut at
    the tag, the tag itself and what is outside the script stay text pieces. A `<script` in a comment, a
    CDATA, the text of a raw text element (textarea, title, style, ...) or inside another tag starts none."""
    text = "\n".join(lines)
    spans: list[tuple[int, int]] = []  # [start, end) of script code in text
    skip = [(m.start(), m.end()) for m in _NOT_SCRIPT.finditer(text)]  # comments, <textarea> text, ...
    pos = 0
    while (m := _SCRIPT_OPEN.search(text, pos)) is not None:
        inside = next((e for a, e in skip if a <= m.start() < e), None)
        if inside is not None:  # `<!-- <script>`: no script, the text rule stays
            pos = inside
            continue
        tag = text.rfind("<", 0, m.start())
        if tag >= 0 and text.rfind(">", 0, m.start()) < tag:  # inside another tag: `title="<script>"`
            pos = m.end()
            continue
        close = _SCRIPT_CLOSE.search(text, m.end())
        if close is None:
            break  # an unclosed script (a cut window): the rest keeps the text rule
        if _js_script(m.group(1)):
            spans.append((m.end(), close.start()))
        pos = close.end()
    return _line_pieces(lines, spans)


def _line_pieces(lines: list[str], spans: list[tuple[int, int]]) -> dict[int, list[tuple[str, bool]]]:
    """Cut the code spans ([start, end) of the joined text) into each line's pieces, (text, is_code)."""
    starts = [0]
    for ln in lines:
        starts.append(starts[-1] + len(ln) + 1)
    parts: dict[int, list[tuple[int, int]]] = {}
    for a, b in spans:
        first = bisect.bisect_right(starts, a) - 1
        last = bisect.bisect_right(starts, max(b - 1, a)) - 1
        for i in range(first, min(last, len(lines) - 1) + 1):
            ls, le = starts[i], starts[i] + len(lines[i])
            ca, cb = max(a, ls), min(b, le)
            if ca >= cb:
                continue
            parts.setdefault(i + 1, []).append((ca - ls, cb - ls))
    out: dict[int, list[tuple[str, bool]]] = {}
    for n, cuts in parts.items():
        raw, pieces, at = lines[n - 1], [], 0
        for ca, cb in cuts:
            if ca > at:
                pieces.append((raw[at:ca], False))
            pieces.append((raw[ca:cb], True))
            at = cb
        if at < len(raw):
            pieces.append((raw[at:], False))
        out[n] = [(t, c) for t, c in pieces if t.strip()]
    return out


def _looks_secret(word: str) -> bool:
    """A bare word that is a value, not a name: letters and digits mixed, and long (12+ with digits in two
    places or more, as random keys have; or 32+)."""
    if not (any(c.isalpha() for c in word) and any(c.isdigit() for c in word)):
        return False
    return len(word) >= 32 or (len(word) >= 12 and len(_DIGIT_RUNS.findall(word)) >= 2)


# ORCH-2499 (FERN-24) / ORCH-2511: the value-shape rule for every file scan (publish, relay file sends,
# evidence files) and every text that is saved or sent (relay texts, ticket notes, evidence): a secret name
# counts only when what follows it has the shape of a value. These are no value: a reference to one
# (`${API_TOKEN}`, `$API_TOKEN`, `%API_TOKEN%`, `{{ token }}`, `/run/secrets/x`; a `${X:-default}` is judged
# by its default), a placeholder (`changeme`, `<your-token>`, `your-token-here`, `xxxx`, `...`), a type
# (`token: string (required)`), the name of a setting or a header (`token_env = "FERN_API_TOKEN"`,
# `["FERN_API_TOKEN", "FERN_ADMIN_TOKEN"]`, `X-Fern-Token`), a nested key (`api_token:` then `file: ./x`),
# a test result after `pass:` (`pass: 12`, `PASS: test_signin`, `PASS: link opens the page`; not words
# after a `pass:` that starts its line, ORCH-2559), a printf conversion, a list of ticket ids, the
# one-time sign-in token of a link (`launch_token=<pagelaunch token>`, single use, gone in minutes) and
# prose (`api_key: read from FERN_API_KEY`, `Password: shown in the log once`). A comment (`#`, `//`, `/* */`,
# doc comments) is read by the same rule, so a comment that names keys passes and a value in it does not.
# Everything else stays a value: `password: hunter2`, `API_TOKEN=s3cr3t...`, `token = "abc123"`,
# `# password=hunter2`, `${X:-hunter2}`. Every token pattern, the spaced and flag values and the stored-key
# check are unchanged; program code is read by _literal (CODE_SUFFIXES).
_REF = re.compile(
    r"\$\{([A-Za-z_]\w*+)(?:(:?[-=?+])([^}\n]*+))?\}|\$[A-Z_][A-Z0-9_]*+(?![\w$])|%[A-Za-z_]\w*+%"
    r"|\{\{[^}\n]*+\}\}|<[A-Za-z][A-Za-z _-]*+>|/run/secrets/[\w./-]++"
    # ORCH-2518: $(command), {token} (a format placeholder) and an angle placeholder with more in it
    # (<base64(user:password)>, <device id>); not one word with a digit (<s3cr3t99>, _names_a_value)
    r"|\$\([^()\n]*+\)|\{[A-Za-z_][A-Za-z_.-]*+\}"
    r"|<[A-Za-z][\w .:()/,+-]{0,80}+>"
)
# ORCH-2518: the default of a local test setting (`${DEVICE_TOKEN:-gps-test}`, `${X:-dev-token}`): words of
# letters only, one of them says it is for tests. Only as a ${X:-default}; a bare `password = gps-test` stays.
_TEST_DEFAULT = re.compile(r"(?i)[a-z]{1,12}+(?:[-_.][a-z]{1,12}+){0,3}+")
_DIGIT_WORDS = frozenset("base64 base32 sha1 sha256 sha512 utf8 utf-8 x509 2fa".split())  # in <...>
_TEST_WORDS = frozenset("test testing demo dev local sample fake mock dummy example".split())


def _test_default(v: str) -> bool:
    """A ${X:-default} for local tests (_TEST_DEFAULT)?"""
    words = re.split(r"[-_.]", v.lower())
    return _TEST_DEFAULT.fullmatch(v) is not None and not _TEST_WORDS.isdisjoint(words)


# ORCH-2518: an Authorization scheme before the value (`Bearer <token>`, `Reader $READER_TOKEN`): the value is
# what follows it; a scheme alone (`"Bearer "`) is no value
_AUTH_SCHEME = re.compile(
    r"(?i)(?:bearer|basic|token|reader|digest|bot|apikey|api-key|jwt|hmac|negotiate|ntlm|key)(?=\s|\Z)\s*+"
)
_HEADER_LABEL = re.compile(r"(?i)(?:authorization|proxy-authorization|x-[a-z0-9-]++)[ \t]*+:[ \t]*+")
_REF_AT = re.compile(r"[\"'`]?+(?:" + _REF.pattern + ")")
_PLACEHOLDER_WORD = re.compile(
    r"(?i)(?:change[-_ ]?me|replace[-_ ]?me|set[-_ ]?me|fill[-_ ]?me[-_ ]?in|x{3,}+|\*{3,}+|\.{3,}+|…"
    r"|[\w-]{1,12}+(?:\.{3}|…)"  # a cut example: eyJ..., sk_...
    r"|todo|tbd|fixme|example[\w-]*+|placeholder|redacted|dummy|n/a|-"
    r"|your[-_ ][A-Za-z_ -]*+|(?:insert|enter|put)[-_ ][A-Za-z_ -]*+[-_ ]here|\[[A-Za-z _-]++\])"
)
_TYPE_WORDS = frozenset(
    "string str text int integer number float bool boolean bytes object array list map dict none null nil"
    " true false required optional any secretstr".split()
)
_ENV_NAME = r"[\"'`]?+[A-Z][A-Z0-9]*+(?:_[A-Z0-9]++)++[\"'`]?+"
_NAMES = re.compile(rf"[\[(]?+\s*+{_ENV_NAME}(?:\s*+,\s*+{_ENV_NAME})*+\s*+,?+\s*+[\])]?+")
_HEADER = re.compile(r"(?i)x-[a-z0-9]++(?:-[a-z0-9]++)*+")
_NESTED_KEY = re.compile(r"[\w.-]++:(?:\s|\Z)")
# a test result after `pass:`: a small count, a count of all (3/3), a test's name, or three or more words
# whose first is no value (_value_word, ORCH-2544: `pass: <password> for root` is a value)
_PASS_RESULT = re.compile(r"(?:\d{1,3}+|\d++\s*+/\s*+\d++)(?=[\s,;]|\Z)|test[\w:.\[\]/-]*+(?=\s|\Z)")
_LINE_START = " \t-*+>|\"'`"  # before a label that starts its line: indent, a bullet, a quote mark
_THREE_WORDS = re.compile(r"(\S++)\s++\S++\s++\S")
_LAUNCH_TOKEN = re.compile(r"[A-Za-z0-9_-]{32}(?=[\s&\"'`]|\Z)")  # pagelaunch: secrets.token_urlsafe(24)
_PROSE_WORDS = frozenset(
    "the a an is are was were in on of to from for with when never not no once and or by at it be".split()
)
# ORCH-2544 (security review of #3542): words after a label are prose unless the first of them is a value:
# letters and digits mixed (6+), a symbol inside the word, a 6+ digit number (4+ after a password word), or
# after a password word any word that does not read like a sentence (a little word, a word people write there,
# an -ed, -ing, -ly word with a little word after it: `Password: shown in the log`, `password: rotated in the
# vault`). `password: hunter2 for the admin account`, `api key: <20 hex> from the vault`, `password: (hunter2)
# for root` and `password: Sunshine for root` are refused. Code and references stay what they were: a dotted
# name (`key: t.key,`, `$0.key`), brackets, quotes or a colon left inside the word (`sessions: [],`,
# `playwright-${{ runner.os }}`, `a:b:c`), a path of letter pieces.
_CODE_MARKS = frozenset("()[]{}<>'\"`")  # left inside a word once its outer brackets are off
# Security review of #3574: a bracket or quote inside a word does not make it code by itself. A generated
# password often has one (`password: <letters, digits, a brace> for root`), so a piece between the marks that
# is a value on its own (6+ with letters and digits mixed in one run; long random letters) makes the whole
# word a value. Only a closed call, index or generic with a plain name in front (`gid('ORCH-300')`,
# `row[item42]`, `Vec<u8>`) stays code, unless its name or a piece of it is a value. After a password word
# any other word with such a mark is judged as a value (by _value_shape, as before #3542).
_CODE_SPLIT = re.compile(r"[()\[\]{}<>'\"`,;]++")
_CALL_WORD = re.compile(r"[A-Za-z_$][\w$]*+(?:[?!]?+\.[A-Za-z_$][\w$]*+)*+([(\[<]).*+")
_CLOSER = {"(": ")", "[": "]", "<": ">"}
_CONTRACTION = re.compile(r"[A-Za-z][a-z]*+'(?:t|s|d|m|ll|re|ve)")
_NUMBERED_NAME = re.compile(r"[A-Za-z_]++\d{1,4}+")
_LETTER_PIECES = re.compile(r"\\?+\|")  # on|off, allowed\|locked_off: a choice of words, not a symbol
_DOTTED = re.compile(r"(?:\$\w++|[A-Za-z_]\w*+)(?:[?!]?+\.[A-Za-z_]\w*+)++")  # this.dataset?.key, m.env!.id
_SYMBOL_INSIDE = re.compile(r".[!@#$%^&*+=~?|]")  # inside a word; `&str`, `*ptr` have it only in front
_FILE_PATH = re.compile(r"(?:~|\.{1,2}+)?+/[\w.-]++(?:/[\w.-]++)*+")
_PATH_PIECE = re.compile(r"[A-Za-z]{1,20}+")  # a piece of a path between / . _ - ~: letters only
_SENTENCE_WORDS = _PROSE_WORDS | frozenset(
    "read shown given written taken hidden seen set sent kept see same only via must should will can comes"
    " lives goes has needs stays changes also still now then here there this that its your our their say use"
    " ask put keep get make check type enter paste copy leave send add remove change do does did don't"
    " may might could would".split()
)
_SENTENCE_END = re.compile(r"[a-z]{2,}(?:ed|ing|ly)")


def _path_word(word: str) -> bool:
    """A file path whose pieces are all plain letters (`./secrets/token.txt`); not `/hunter2`, `/hunter`."""
    if _FILE_PATH.fullmatch(word) is None:
        return False
    pieces = [p for p in re.split(r"[/._~-]", word) if p]
    return len(pieces) >= 2 and all(_PATH_PIECE.fullmatch(p) for p in pieces)


def _piece_value(piece: str) -> bool:
    """A piece between code marks that is a value on its own: 6+ long with letters and digits mixed in one
    run (`vL7pR4z`; not a name next to a number: `playwright-1.64.1-$`, `ORCH-300`), or long random letters.
    Symbols do not count here: operators sit between pieces of code all the time."""
    p = piece.strip(".:!?")
    letters = any(c.isalpha() for c in p)
    runs = re.findall(r"[A-Za-z0-9]++", p)
    if any(not r.isdigit() and not r.isalpha() for r in runs):
        return len(p) >= 6 and not p.lower().startswith(tuple(_DIGIT_WORDS))
    flips = sum(a.islower() != b.islower() for a, b in zip(p, p[1:], strict=False))
    return letters and len(p) >= 21 and flips * 3 >= len(p)


def _marked_value(raw: str, inner: str, password: bool = False) -> bool:
    """Is a word with a bracket or quote left inside a value (security review of #3574)? raw: the word as
    written, inner: without its outer brackets, password: the label is a password word."""
    if _CONTRACTION.fullmatch(inner):
        return False  # don't, it's, user's: a plain word
    pieces = [x for p in _CODE_SPLIT.split(inner) if (x := p.strip(".:!?"))]
    call = _CALL_WORD.fullmatch(raw)
    if call is not None and raw.endswith(_CLOSER[call.group(1)]):
        # a closed call, index or generic: code unless its name is a value itself (`Xk9mQ2(...)`) or a piece
        # is one; a name with a number at its end (item42, user1) is an identifier here
        name = raw[: call.start(1)]
        if any(_piece_value(p) for p in re.split(r"[?!]?+\.", name)):
            return True
        if password and not ("." in name or "_" in name):
            return True  # after a password word only a dotted or snake_case call is code (os.getenv('X'))
        return any(
            _looks_secret(p) or (_piece_value(p) and (password or not _NUMBERED_NAME.fullmatch(p)))
            for p in pieces
        )
    # after a password word only code shapes pass; after another label the pieces must read like names
    return password or any(_piece_value(p) for p in pieces) or not _reads_as_code(inner)


_NAME_RUN = re.compile(r"[A-Za-z0-9_]++")
_NAME_DIGITS = re.compile(r"(?<=[A-Za-z])\d{1,3}+")
# getElementById, innerHTML: a capital with one small letter after it only as a short word names are made of
_CAMEL_NAME = re.compile(
    r"[a-z]*+(?:[A-Z]{1,5}[a-z]{2,}+|(?:Id|By|To|Of|In|On|At|Is|As|Or|If|No|Up|Do|Go|Db|Ui|Io|Os|Fn|Ms)(?![a-z]))*+"
    r"[A-Z]{0,5}+"
)
_ACRONYM = re.compile(r"[A-Z]{2,}+")


def _name_part(part: str) -> bool:
    """One part of a name between underscores: a short number, a word of the program (utf8, sha256sum) or a
    camelCase word with at most two short numbers inside (getElementById, Uint8Array, keyB64, v2beta1)."""
    if part.isdigit():
        return len(part) <= 5
    if part.lower().startswith(tuple(_DIGIT_WORDS)):
        return True
    letters, groups = _NAME_DIGITS.subn("", part)
    return groups <= 2 and letters.isalpha() and _CAMEL_NAME.fullmatch(letters) is not None


def _reads_as_code(inner: str) -> bool:
    """Do the pieces of a word with a bracket or quote inside read like program code: every run of letters
    and digits a name (`fetch(url,`, `Map<String,`, `f"{prefix}-{id}`), and small letters in the majority
    (ORCH-2564)? A random key or token does not: its runs start with a digit, mix digits in everywhere or
    change case at random (`api_key: <17 random characters, a brace inside> works on staging now` passed
    after a label that is no password word, when no piece between the marks was 6+ long and mixed)."""
    runs = _NAME_RUN.findall(inner)
    if not all(_name_part(p) for r in runs for p in r.split("_") if p):
        return False
    alnum = "".join(runs).replace("_", "")
    if len(alnum) >= 10 and (
        sum(c.isdigit() for c in alnum) * 10 > len(alnum) * 3 or len(re.findall(r"\d++", alnum)) >= 3
    ):
        return False  # digits all over the word (`<5 hex>(<5 hex>`): a name has a number or two
    if any(len(_ACRONYM.findall(r)) >= 2 for r in runs if not r.isupper()):
        return False  # two runs of capitals in one mixed-case name: random letters
    mixed = "".join(c for r in runs if not (r.islower() or r.isupper()) for c in r if c.isalpha())
    return len(mixed) < 8 or sum(c.isupper() for c in mixed) * 20 <= len(mixed) * 9


_RARE_MARKS = frozenset("#%^~|\\@!*?$&+=;`")  # symbols a generated password has and a name or path does not
_PLAIN_RUN = re.compile(r"[a-z]{4}|[A-Z]{5}|\d{4}")
_CLASS_RANGE = re.compile(r"[A-Za-z0-9]-[A-Za-z0-9]")  # a-z, 0-9 in a pattern: no random letters


def _generated(w: str) -> bool:
    """Does a word read like a generated password: symbols of several kinds between short runs of letters
    and digits that change case or kind at random (ORCH-2571)? After a label that is no password word such a
    word passed when it had a bracket or quote inside or was cut into short pieces by its symbols, and words
    followed it (`token: <16 generated characters> from the vault`). Code, paths, web addresses and patterns
    do not read like this: their runs are names (`request.headers['x']?.split('`, `[A-Za-z0-9_-]{32}`)."""
    if len(w) < 10 or "://" in w or _PLAIN_RUN.search(w) is not None:
        return False  # a word or a number inside (path, 2026, forEach): a name, a date, quoted code
    marks = {c for c in w if not c.isalnum() and c != "_"}
    if len(marks) < 3:
        return False
    pairs = odd = 0
    for run in re.findall(r"[A-Za-z0-9]++", _CLASS_RANGE.sub(" ", w)):
        for a, b in zip(run, run[1:], strict=False):
            pairs += 1
            odd += (a.islower() and b.isupper()) or (a.isdigit() != b.isdigit())
    if odd >= 2 and odd * 10 >= pairs * 3:
        return True
    return odd >= 1 and len(marks & _RARE_MARKS) >= 2


def _inner_word(word: str) -> str:
    """A word without its outer brackets, quotes and end marks: (hunter2), -> hunter2."""
    return word.rstrip(".,;:!?").lstrip("([{<'\"`").rstrip(")]}>'\"`").rstrip(".,;:!?")


def _result_call(word: str) -> bool:
    """A closed call, index or generic with a plain name in front and nothing inside that mixes letters and
    digits in one run of 6 or more: foo(), Vec<u8>, snapshot[home-1280]; not f(Summer2024)."""
    raw = word.rstrip(".,;:!?")
    call = _CALL_WORD.fullmatch(raw)
    if call is None or not raw.endswith(_CLOSER[call.group(1)]):
        return False
    inside = raw[call.start(1) :]
    return not any(_piece_value(x) for p in _CODE_SPLIT.split(inside) if (x := p.strip(".:!?")))


def _pass_value(word: str, runner: bool = False) -> bool:
    """The first word after `pass:` (also a short form of password): a value by the plain rule, as a test
    result line has plain words (`PASS: link opens the page`); a word with a bracket or quote inside is judged
    as after a password word (security review of #3585). runner: the label is PASS in capitals, the mark a
    test runner prints: there a closed call, index or generic stays code by the plain rule (`PASS: foo()
    works`, `PASS: Vec<u8> round trip`, `PASS: snapshot[home-1280] matches`, ORCH-2571), unless a piece
    inside it mixes letters and digits (`PASS: f(Summer2024)` is refused as before)."""
    if _value_word(word):
        return True
    if _CODE_MARKS.isdisjoint(_inner_word(word)) or (runner and _result_call(word)):
        return False
    return _value_word(word, True)


def _value_word(word: str, password: bool = False, nxt: str = "") -> bool:
    """Is the first word after a label a value, so the words after it are no prose (ORCH-2544)? password: the
    label is a password word. nxt: the second word."""
    w = _inner_word(word)
    dotted = _DOTTED.fullmatch(w) is not None and not any(_looks_secret(p) for p in w.split("."))
    if not w or dotted or _path_word(w):
        return False  # [], t.key, this.dataset?.key, $0.key, ./secrets/token.txt
    if _generated(w):
        return True
    if not _CODE_MARKS.isdisjoint(
        w
    ):  # gid('ORCH-300') is code; a value with a bracket or quote inside is not
        return _marked_value(word.rstrip(".,;:!?"), w, password)
    if ":" in w:  # an id of parts (openai:reviews:$100:2026-11-17): a value only when a part is one
        return any(_value_word(p, password, nxt) for p in w.split(":") if p)
    pieces = _LETTER_PIECES.split(w)
    if len(pieces) > 1 and all(re.fullmatch(r"[A-Za-z_-]++", p) for p in pieces):
        return any(_value_word(p, password, nxt) for p in pieces)  # on|off: each choice judged
    letters, digits = any(c.isalpha() for c in w), any(c.isdigit() for c in w)
    if letters and digits:
        return len(w) >= 6 and not w.lower().startswith(tuple(_DIGIT_WORDS))  # base64url, sha256sum
    if digits:  # pin: 1234 for the door, token: 123456 for the login; pass: 1280, 1920 and 390
        return w.isdigit() and len(w) >= (4 if password else 6)
    if letters and _SYMBOL_INSIDE.search(w):
        return True
    flips = sum(a.islower() != b.islower() for a, b in zip(w, w[1:], strict=False))
    if len(w) >= 21 and flips * 3 >= len(w):
        return True  # random letters flip case often; a camelCase name (contentModificationDateKey) rarely
    if not password:
        return False
    p = w.lstrip("/~").lower()
    if p in _SENTENCE_WORDS:
        return False
    return not (_SENTENCE_END.fullmatch(p) and nxt.strip(".,;:").lower() in _PROSE_WORDS)


# ORCH-2511 (29 Nov): a text that is saved or sent (relay text, ticket note, evidence, a log or document given
# as a file) often quotes program code, and a quoted line is read as the code file itself would be, in four
# narrow places: (1) the parameters of a named function on its line (`fn mac(secret: &[u8])`, `def
# check(token: str)`); (2) a value that is a type no password is written as: a reference (`&[u8]`, `&str`,
# `&mut T`, `&'a T`), a generic (`Option<String>`, `Vec<u8>`), a slice (`[u8; 32]`) or a path (`auth::Token`);
# (3) a value that is a call of a dotted, `::` or snake_case name with its brackets closed on the line and
# only code after it (`make_token(&s)`, `std::env::var("APP_SECRET")?`, `os.getenv("X")`); (4) the lines of a
# closed fenced block that names a programming language (```rust). In all four a quoted literal and a
# random-looking word are a value, as in a code file, and so is any bare word with a digit in it
# (_text_code_value: stricter than a code file). Everything else in a text keeps the value-shape rule:
# `password: hunter2`, `password: &hunter2`, `password = Summer(2024)`, `token = get(1`.
_FN_HEAD = re.compile(
    r"(?<![\w$])(?:fn|def|func|function|fun)[ \t]++[A-Za-z_$][\w$.:]*+[ \t]*+(?:<[^>\n]*+>)?+[ \t]*+"
    r"\([^)\n]*+\Z"
)
_PATH = r"[A-Za-z_][A-Za-z_]*+(?:::[A-Za-z_]\w*+)*+"
_TYPE_END = r"(?=[ \t]*+(?:[,;){}`=]|->|\Z))"  # what follows a type: the next parameter, the body, the end
_GENERIC = _PATH + r"<[A-Za-z&\['(][\w \t,:<>&'\[\];()]{0,200}?>" + _TYPE_END
_PLAIN_TYPE = (
    r"(?:str|String|Self|self|Path|PathBuf|OsStr|CStr|bool|char|[ui](?:8|16|32|64|128|size)|f32|f64)(?!\w)"
)
_SLICE = r"\[(?:" + _PLAIN_TYPE + r"|[A-Z](?!\w))(?:;[ \t]*+\w++)?+\]"  # [u8], [u8; 32], [T]: never [abc123]
_TYPE_PATH = r"[A-Za-z_][A-Za-z_]*+(?:::[A-Za-z_]\w*+)++(?![\w(])"  # auth::Token
_CODE_TYPE = re.compile(
    r"`?+(?:(?:impl|dyn)[ \t]++)?+(?:"
    r"&(?:'[a-z_]\w*+[ \t]++|mut[ \t]++){1,2}+" + _PATH + r"(?![\w(<:])"  # &mut T, &'a T, &'a mut T
    r"|&?+(?:'[a-z_]\w*+[ \t]++)?+(?:mut[ \t]++)?+(?:" + _SLICE + "|" + _GENERIC + "|" + _TYPE_PATH + ")"
    r"|&" + _PLAIN_TYPE + ")" + _TYPE_END
)
_CODE_CALL = re.compile(
    r"[`]?+(?:&(?:mut[ \t]++)?+|\*|await[ \t]++)?+"
    r"(?:[A-Za-z_]\w*+(?:(?:\.|::)[A-Za-z_]\w*+)++|[A-Za-z][A-Za-z0-9]*+_\w++)\("
)
CODE_FENCES = frozenset(
    "rust rs python py typescript ts tsx javascript js jsx go golang swift kotlin kt java scala c h cpp c++"
    " cc csharp cs ruby rb php dart lua elixir ex zig".split()
)
_FENCE = re.compile(r"[ \t]{0,3}+(`{3,}+|~{3,}+)[ \t]*+([\w+#-]*+)[^`\n]*+\Z")


_CALL_TAIL = re.compile(  # after a call: ?, .await, .method(...), then the statement's end
    r"(?:\?|\.[A-Za-z_]\w*+(?:\([^()\n]*+\))?+)*+[ \t]*+[;,){`]*+[ \t]*+(?:(?://|#).*+)?+\Z"
)
_PARAM_START = re.compile(r"[(,][ \t]*+(?:(?:mut|pub|self\.|this\.|&|\*{1,2}|\.\.\.)[ \t]*+)*+\Z")
_WORD = re.compile(r"[^\s,;()\[\]{}<>:=`'\"&|?]++")


def _call_end(v: str) -> int:
    """Where the round brackets of a call close on its line (`make_token(&s)`), or -1 (`get(1`)."""
    depth = 0
    for i, c in enumerate(v[:400]):
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth <= 0:
                return i + 1 if depth == 0 else -1
    return -1


_COMPARED_WORD = re.compile(r"=++\s*+([\"'])([A-Za-z][A-Za-z _-]{0,39}+)\1")


def _quoted_word_compare(t: str, start: int, before: str, fenced: bool) -> bool:
    """Is the value at t[start:] a comparison (`== 'Escape'`, `=== "Enter"`) with a literal of plain letters,
    inside quoted code: a fenced block, or one inline code span (a backtick before the name, none between it
    and the literal, one after the literal)? ORCH-3206."""
    m = _COMPARED_WORD.match(t, start)
    if m is None:
        return False
    if fenced:
        return True
    return before.count("`") % 2 == 1 and "`" not in t[start : m.end()] and "`" in t[m.end() :]


def _quoted_code(before: str, value: str) -> bool:
    """Is the value of a secret name in a text a piece of quoted program code: a parameter of a named
    function, a type, or a call with nothing but code after it (see _FN_HEAD)?"""
    v = value.lstrip()
    if _CODE_TYPE.match(v) is not None:
        return True
    if _FN_HEAD.search(before) is not None and _PARAM_START.search(before) is not None:
        return True
    if _CODE_CALL.match(v) is None:
        return False
    end = _call_end(v)
    return end > 0 and _CALL_TAIL.match(v, end) is not None


def _text_code_value(value: str) -> bool:
    """Is quoted code in a text (_quoted_code, a fenced block) a secret value? What a code file counts
    (_literal: a quoted literal, a random-looking word), and, stricter than a code file, any bare word with a
    digit in it that is no type and no call: `password = hunter2` stays a value in a ```rust block and in
    `def f(password: hunter2)`. A backtick is markdown's only before a type or a call, else a string's."""
    v = value.lstrip()
    if v.startswith("`") and (_CODE_TYPE.match(v) is not None or _CODE_CALL.match(v) is not None):
        v = v[1:]
    if _literal(v):
        return True
    typed = _TYPED_VALUE.match(v)
    for part in (v, v[typed.end() :] if typed is not None else ""):
        w = part[_OPENERS.match(part).end() :]
        if not w or _CODE_TYPE.match(w) is not None:
            continue
        word = _WORD.match(w)
        if word is None or not any(c.isdigit() for c in word.group(0)):
            continue
        if re.fullmatch(_PLAIN_TYPE, word.group(0)) is None and _CODE_NEXT.match(w, word.end()) is None:
            return True
    return False


def code_fence_lines(lines: list[str]) -> set[int]:
    """The line numbers (from 1) inside a closed fenced block that names a programming language."""
    inside: set[int] = set()
    n = 0
    while n < len(lines):
        m = _FENCE.match(lines[n].rstrip("\r"))
        n += 1
        if m is None or m.group(2).lower() not in CODE_FENCES:
            continue
        mark = m.group(1)
        for end in range(n, len(lines)):
            closing = lines[end].strip()
            if closing.startswith(mark) and not closing.strip(mark[0]):
                inside.update(range(n + 1, end + 1))
                n = end + 1
                break
    return inside


_REF_CHAIN = re.compile(r"(?:(?:" + _REF.pattern + r")[-_/.:@]?+){2,}+")
# a quote, then a word right after it ('s is not one)
_GLUED = re.compile(r"[\"'`](?!s(?![A-Za-z0-9]))[A-Za-z0-9]")


def _quoted(v: str) -> tuple[str, str] | None:
    """(content, after) of a value that starts with a quoted text, else None."""
    m = _QUOTED.match(v)
    if m is None:
        return None
    after = v[m.end() :]
    return m.group(2), after[1:] if after.startswith(m.group(1)) else after


# ORCH-4718: a file's name after a label (`token: guide-full.png`): two or more pieces, each a plain word or
# a short number (_LINK_WORD), then a common ending. `Xk9mQ27z.png` and `sunshine.html` stay values.
_FILE_NAME = re.compile(
    r"([A-Za-z0-9][\w.-]{0,120})\.(?i:png|jpe?g|gif|webp|heic|avif|svg|pdf|mp4|m4v|mov|webm|mp3|m4a|wav|csv"
    r"|xlsx|docx|pptx|html|css|js|ts|py|md|txt|json)"
)


def _file_name(v: str) -> bool:
    m = _FILE_NAME.fullmatch(v)
    pieces = [p for p in re.split(r"[._-]", m.group(1)) if p] if m is not None else []
    return len(pieces) >= 2 and all(_LINK_WORD.fullmatch(p) and not _CONSONANTS.search(p) for p in pieces)


# ORCH-4718: `**Tokens:** 5.2M`: the end of a bold label is no part of the value
_BOLD_END = re.compile(r"(?:\*\*|__)(?=[\s|]|\Z)[ \t]*+")
# an amount after "tokens" (what a run used): 5.2M, 12 500, ~3,400, 12k; six digits in a row can be a code
_AMOUNT = re.compile(
    r"[~≈<>]?(?:\d{1,3}(?:[., '’]\d{3}){1,3}|\d{1,5}(?:[.,]\d{1,2})?) ?(?:k|m|mio|bn)?(?=[\s*|,;)/]|\Z)", re.I
)
# ORCH-6067: a line of a program file in a review note (`secretrun.py:412`, `mcpoauth.py:120-188`): a file
# name with a code extension, the number right after the colon, only closing punctuation behind it
_CODE_FILE = re.compile(r"(?i)[\w-]\.(?:py|js|ts|rs|swift|go|sh|css|html|md)\Z")
_LINE_REF = re.compile(r"\d{1,5}+(?:[-–]\d{1,5}+)?+(?=[`'\")\],.;*]*+(?:\s|\Z))")

# `var KEY = 'orch-theme'` quoted in a text: a named constant of a program, read as the code file would be
_DECLARED = re.compile(r"(?<![\w.-])(?:var|let|const)[ \t]++\Z")


def _names_a_value(v: str) -> bool:
    """Is the text (a value or a quoted literal's content) a reference, a placeholder, a type or a name?"""
    from orch import phone_view

    v = v.strip().rstrip(",;")
    if not v:
        return True
    if (r := _REF.fullmatch(v)) is not None:
        if v.startswith("<"):  # <your-token>, <base64(user:password)> name one; <s3cr3t99> in brackets is one
            return all(w.lower() in _DIGIT_WORDS for w in re.findall(r"[\w-]*\d[\w-]*", v))
        if v.startswith("$("):  # $(cat .token); not $(echo hunter2) or a quoted text in it
            inner = v[2:-1].split()
            return (
                bool(inner)
                and inner[0] not in ("echo", "printf")
                and not any(c in v for c in "\"'`")
                and not any(_looks_secret(w) for w in inner)
            )
        if r.group(2) not in ("-", ":-", "=", ":=", "+", ":+"):
            return True
        default = (r.group(3) or "").strip()
        return _test_default(default) or not _value_shape(default)
    if _REF_CHAIN.fullmatch(v) is not None:
        # only references with a mark between them and no letter or digit of its own: "{prefix}-{id}",
        # ${HOST}:${PORT} (ORCH-3140); each one is judged as it would be alone (<s3cr3t99>, ${X:-hunter2})
        return all(_names_a_value(m.group(0)) for m in _REF.finditer(v))
    if (h := _HEADER_LABEL.match(v)) is not None:  # "Authorization: Bearer $API_TOKEN" in a string
        return _names_a_value(v[h.end() :])
    if (a := _AUTH_SCHEME.match(v)) is not None:  # "Bearer ", "Bearer ${API_TOKEN}", Reader <token>
        return a.end() == len(v) or _names_a_value(v[a.end() :])
    if _PLACEHOLDER_WORD.fullmatch(v) or _NAMES.fullmatch(v) or _HEADER.fullmatch(v):
        return True
    if _file_name(v):
        return True
    if _plain_link(v):
        return True  # `tokens: https://severin.io/branding/tokens.json`: where a value lives (ORCH-4078)
    if (
        _IDENT.fullmatch(v)
        and "_" in v.strip("_")
        and not any(c.isdigit() for c in v)
        and phone_view.secret_name(v)
    ):
        return True  # "api_key", "auth_token": the name of a field, not its value ("secret" alone is one)
    return re.split(r"[\s,(|]", v, maxsplit=1)[0].lower() in _TYPE_WORDS


# A plain web address (ORCH-4078): a scheme, a host with a dot and a path, nothing else, every part of it
# plain words. No user or password in it (password-in-url reads that), no query or fragment (`?token=...`), no
# piece of host or path that could be a key: a capability link (a webhook's or a share link's random path, a
# tunnel's random host) stays a value. After a secret name a plain link says where a value is, it is none.
_PLAIN_LINK = re.compile(r"(?i)https?://([a-z0-9.-]+)(?::\d{1,5})?((?:/[A-Za-z0-9._~-]*)*)")
# one piece between dots, dashes, underscores and slashes: a word (`branding`, `Tokens`, `API`) or a short
# number or version (`v1`, `2026`, `x86`)
_LINK_WORD = re.compile(r"[A-Z]?[a-z]{1,20}|[A-Z]{1,8}s?|[A-Za-z]{0,3}\d{1,4}[a-z]{0,2}")
_CONSONANTS = re.compile(r"(?i)[^aeiouy\d]{6}")  # six consonants in a row: random letters, not a word


def _plain_link(v: str) -> bool:
    m = _PLAIN_LINK.fullmatch(v) if len(v) <= 200 else None
    if m is None or "." not in m.group(1).strip("."):
        return False
    pieces = [p for p in re.split(r"[/._~-]", m.group(1) + "/" + m.group(2)) if p]
    return len(pieces) <= 16 and all(
        _LINK_WORD.fullmatch(p) is not None and _CONSONANTS.search(p) is None for p in pieces
    )


def _value_shape(value: str) -> bool:
    """Does the text after a secret name's separator have the shape of a value (see _REF)?"""
    v = value.strip()
    if (m := _TRIPLE.match(v)) is not None:
        # password = """hunter2""": a text in three quotes (TOML, Python) is the value it holds, closed on
        # its line or not (ORCH-5604). An empty one, or one that opens a block, holds none on this line.
        end = _triple_end(v, m.group(1), m.end())
        return not _names_a_value(v[m.end() : end if end >= 0 else len(v)].strip().rstrip("\\"))
    if (q := _quoted(v)) is not None:
        if not q[0] and _DOUBLED.match(v) is not None:
            return _value_shape(v[2:])  # ""hunter2"": the shell joins it to hunter2 (ORCH-2571)
        return not _names_a_value(q[0])
    if _NESTED_KEY.match(v):
        return False
    r = _REF.match(v)
    if r is not None and _GLUED.match(v, r.end()) is not None:
        r = None  # $NAME'x9Kq..., <token>"x9Kq...: the quote does not end it, a word is joined (ORCH-3140)
    if r is not None and (r.end() == len(v) or v[r.end()].isspace() or v[r.end()] in ",;\"'`)"):
        return not _names_a_value(r.group(0))  # also the end of the string it is in: -H "X-Key: $API_KEY"
    if (a := _AUTH_SCHEME.match(v)) is not None and a.end() < len(v):
        return _value_shape(v[a.end() :])  # Authorization: Bearer <token>, Reader $READER_TOKEN
    first, _, rest = v.partition(" ") if v.split() else ("", "", "")
    if _plain_link(first.rstrip(",;`")):
        # `token: https://x.example.com/a Kx9mQ...`: a value after the link. One word is judged as a bare
        # value is; words after it (`see the docs`) only by a random-looking piece
        rest = rest.strip()
        return _random_piece(rest) or (len(rest.split()) == 1 and _value_shape(rest))
    return not _names_a_value(first.rstrip(",;`"))  # `token: String` in backticks: the type, not "String`"


# ORCH-5205: a test script that sets a dummy cookie (`document.cookie='kept=1; path=/'`, `session=1`) was
# refused in every file that is no code file by its name (a `.command` script, a note, a file inside a zip).
# In a text one digit after a secret name is a flag or a count, never a key (`session=1`, `token=0`; see
# _nothing_follows for what may come after it, so `session=12` and `pin: 1234` stay judged as before).
# After a cookie name a cookie text (`name=value; name=value`) is no value when each pair is such a digit or
# a cookie setting (path, max-age, ...) with a value of that setting's own shape; the names inside it are
# still judged one by one.
_SMALL_NUMBER = re.compile(r"[\"'`]?+\d[\"'`]?+")
# the line's end, closing brackets, or `,`/`;` and a space with the next `name=`, call or
# cookie flag: never a next item of a list (`pin: 4, 8, 1`) or a bare value (`token=1, <key>`)
_AFTER_DUMMY = re.compile(
    r"\s*+(?:[)\]}]\s*+)*+"
    r"(?:\Z|[,;](?:\s*+\Z|\s++(?:[\w.-]++\s*+[=(]|(?i:secure|httponly|partitioned)(?![^\s;\"'`]))))"
)
_COOKIE_SETTINGS = {
    name: re.compile(shape, re.I)
    for name, shape in (
        ("path", r"/[\w./-]*+"),
        ("domain", r"\.?+(?:localhost|[a-z0-9-]++(?:\.[a-z0-9-]++)++)"),
        ("max-age", r"-?+\d++"),
        ("expires", r"(?:[a-z]{3,9},\s*+)?+\d{1,2}[ -][a-z]{3}[ -]\d{2,4} \d\d:\d\d:\d\d(?: GMT)?+"),
        ("samesite", r"lax|strict|none"),
        ("priority", r"low|medium|high"),
        ("secure", ""),
        ("httponly", ""),
        ("partitioned", ""),
    )
}


def _nothing_follows(rest: str) -> bool:
    """Is `rest`, what follows a dummy digit or cookie text, no part of its value?"""
    return _AFTER_DUMMY.match(rest) is not None and not _random_piece(rest)


def _dummy_digit(value: str) -> bool:
    m = _SMALL_NUMBER.match(value)
    return m is not None and _nothing_follows(value[m.end() :])


def _dummy_cookie(value: str) -> bool:
    """Is the text after a cookie name a cookie text whose pairs are all one digit or cookie settings?"""
    q = _quoted(value.strip())
    if q is not None and not _nothing_follows(q[1]):
        return False  # 'kept=1' + more: what is joined to it is not read here
    seen = False
    for pair in (q[0] if q is not None else value).split(";"):
        name, eq, v = (x.strip() for x in pair.partition("="))
        if not name and not eq:
            continue
        shape = _COOKIE_SETTINGS.get(name.lower())
        if shape is not None:
            if shape.fullmatch(v) is None or _random_piece(v):
                return False
        elif not eq or re.fullmatch(r"[\w.-]++", name) is None or _random_piece(name):
            return False
        elif re.fullmatch(r"\d", v) is None:
            return False
        else:
            seen = True
    return seen


# an empty pair of quotes with a word right after it (not a third quote: that is _TRIPLE)
_DOUBLED = re.compile(r"""(["'])\1(?=[^\s,;:)\]}+"'`])""")
# ORCH-5604: three quotes open a text (TOML's multi-line string, Python's), with Python's prefix letters
_TRIPLE = re.compile(r"""(?:(?<!\w)[rRbBuUfF]{1,2})?+(\"{3}|'{3})""")
# three or more words of letters only, with the marks of a sentence: what a docstring holds, never a key
_PLAIN_WORDS = re.compile(r"(?:\(?+[^\W\d_]++(?:[-'’][^\W\d_]++)*+[).,;:!?]*+(?:\s++|\Z)){3,}+")
# a name, its separator and three quotes that open a block at the end of the line: the value is below
# ORCH-6478: the type between a name and its `=` (`str`, `Optional[str]`, `str | None`)
_ANNOTATION = (
    r"(?:[A-Za-z_]\w{0,30}+\.)?+(?i:str|string|bytes|any|final|optional|union|annotated|classvar|secretstr"
    r"|secretbytes|literalstring)\b(?:\[[^=\n]{0,80}?\])?+(?:[ \t]*+\|[ \t]*+[\w.]{1,40}+){0,4}+"
    r"[ \t]*+=(?![=>])"
)
_ANNOTATED = re.compile(_ANNOTATION + r"[ \t]*+")
_CODE_REFERENCE = re.compile(r"[A-Za-z_][\w.]*+[(\[]|[A-Za-z_]++(?:\.[A-Za-z_]++)++(?=[\s,;)#]|\Z)")
_TRIPLE_OPEN = re.compile(
    r"""(?<![\w.-])([\w.-]++)["'`\]]*+\s*+(?:=>|:=|[?+]?=|:\s*+""" + _ANNOTATION + r"""|:)\s*+"""
    r"""(?:(?<!\w)[rRbBuUfF]{1,2})?+(\"{3}|'{3})[ \t\r\\]*+\Z"""
)


def _triple_end(s: str, q: str, pos: int = 0) -> int:
    """Where the three quotes q close a text in s (from pos), or -1. Three quotes with a backslash right
    before them (an odd number) start with an escaped quote and close nothing: the text goes on."""
    while (i := s.find(q, pos)) >= 0:
        back = i
        while back > pos and s[back - 1] == "\\":
            back -= 1
        if (i - back) % 2 == 0:
            return i
        pos = i + 1
    return -1


# ORCH-5870: Python's `lambda:` before a value was read as a nested key (_NESTED_KEY) or as prose
_LAMBDA = re.compile(
    r"lambda(?:[ \t]++[A-Za-z_]\w*+(?:[ \t]*+,[ \t]*+[A-Za-z_]\w*+)*+)?+[ \t]*+:[ \t]++(?=\S)"
)


def _lambda_value(t: str, start: int) -> bool:
    """Does a lambda at t[start:] give a value: a quoted one, or a bare word that is no name or call?"""
    m = _LAMBDA.match(t, start)
    if m is None:
        return False
    body = t[m.end() :].strip()
    if _quoted(body) is not None:
        return _value_shape(body)
    first = body.split(None, 1)[0]
    return not _names_a_value(first.rstrip(",;`")) and _value_word(first)


FENCED = "fenced"  # a line of a fenced code block in a text: read as code, a bare digit word a value

# the next label of a list (`"password:" "secret:"`): a few plain words and a colon, never a value
_LABEL_TEXT = re.compile(r"[A-Za-z]++(?:[ _-][A-Za-z]++){0,2}+:[ \t]*+")
_APOSTROPHE = re.compile(r"(?<=\w)'(?=\w)")  # don't, it's: no quote


def _after_quoted_label(t: str, start: int, before: str) -> str | None:
    """ORCH-6104: the quoted value that follows a quoted label (`password:` `hunter2`), else None. The quote
    at t[start] closes the string the name sits in; read together with the value's opening quote it made an
    empty or blank text, and the value passed."""
    c = t[start : start + 1]
    if c not in ('"', "'", "`"):
        return None
    words = _APOSTROPHE.sub("", before)
    if (words.count(c) - words.count("\\" + c)) % 2 == 0:
        return None
    rest = t[start + 1 :].lstrip(" \t")
    if _TRIPLE.match(rest) is None and _DOUBLED.match(rest) is None:
        q = _quoted(rest)
        if q is None or not q[0].strip() or _LABEL_TEXT.fullmatch(q[0]) is not None:
            return None
    return rest


def _judge_bare_label(tail: str, before: str, code: bool | str, test: bool) -> bool:
    """The name, its separator and the quoted value (tail), judged as `password: "hunter2"`: the label's
    closing quote left out and no quote left before the name, so this is never read as a quoted label again
    (one step, also on a line full of quotes). Only this name: the line's other names get their own turn."""
    from orch import phone_view

    hit = next(phone_view._SECRET_KV._hits(tail), None)
    if hit is None:
        return False
    words = re.sub(r"[\"'`]", "", before)
    start = len(words) + hit.end() - len(hit.group(3))
    return _judge(words + tail, hit, start, code, words + tail[: hit.start()], test)


# ORCH-6478 (#6351): JavaScript that hands one key on: `key:t.key || ''`, `dataKey: row.key,`,
# `const key = t => window.Helpers?.ticketKey?.(t) || '';`. The value is a chain of plain names that ends in a
# key's name, with nothing or an empty text as its fallback: a reference, never the key itself.
_JS_NAME = r"[A-Za-z_$][A-Za-z_$]{0,39}+"
_KEY_COPY = re.compile(
    r"(?<![\w.$-])([A-Za-z_$][\w$]{0,39}+)[ \t]*+(?::|=(?![=>]))[ \t]*+"
    rf"(?:(?:{_JS_NAME}|\([ \t]*+{_JS_NAME}[ \t]*+\))[ \t]*+=>[ \t]*+)?+"
    rf"({_JS_NAME}(?:\??\.{_JS_NAME}){{1,6}}+)(?:(?:\?\.)?+\((?:{_JS_NAME})?+\))?+"
    r"(?:[ \t]*+(?:\|\||\?\?)[ \t]*+(?:''|\"\"|``|null\b|undefined\b))?+(?=[ \t]*+[,;)}])"
)


def _key_copy(m) -> bool:
    """Is a _KEY_COPY match a reference? A name that only ever holds a secret (apiKey, token, password:
    _strong_name) and a chain that looks random keep the usual rule."""
    from orch import phone_view

    name, chain = m.group(1), m.group(2)
    return (
        phone_view.secret_name(name)
        and not _strong_name(name)
        and phone_view.secret_name(re.split(r"\??\.", chain)[-1])
        and _LETTER_RUN.search(chain) is None
    )


def _without_key_copies(line: str) -> str:
    """The line with each reference blanked out (same length, so columns stay), for the strict rule."""
    return _KEY_COPY.sub(lambda m: " " * len(m.group(0)) if _key_copy(m) else m.group(0), line)


def _judge_annotated(t: str, hit, start: int, code: bool | str, before: str, test: bool) -> bool:
    """ORCH-6478: `api_token: str = "x"` in a text, judged as `api_token = "x"`: the type is no value, the one
    after the `=` is. False when no type stands there (or the value is none): the usual rule goes on."""
    from orch import phone_view

    typed = _ANNOTATED.match(t, start)
    if typed is None:
        return False
    value = t[typed.end() :]
    if _CODE_REFERENCE.match(value) is not None:  # os.environ["X"], field(default="x"), settings.token: code
        return _literal(value, name=hit.group(1), test=test, lenient=True)
    tail = f"{hit.group(1)} = {value}"
    bare = next(phone_view._SECRET_KV._hits(tail), None)
    if bare is None:
        return False
    at = len(before) + bare.end() - len(bare.group(3))
    return _judge(before + tail, bare, at, code, before, test)


_PLACE_VALUE = re.compile(r"([A-Za-z_]\w*+)(?::\d{1,6}+)?+(?=[`'\")\],.;:*]*+(?:\s|\Z))")
_DEFINED = re.compile(r"^[ \t]*+(?:async[ \t]++)?+(?:def|class)[ \t]++(\w++)", re.M)


_PLACE_LABEL = re.compile(r"[`'\")\]*]*+\s*+(?::|=)")  # after a place: the function name read as a label


@functools.cache
def _own_modules() -> frozenset[str]:
    return frozenset(p.stem for p in Path(__file__).parent.glob("*.py"))


@functools.lru_cache(maxsize=256)
def _defined_in(module: str) -> frozenset[str]:
    """The functions and classes of orch's own module `module` (one of _own_modules)."""
    try:
        text = (Path(__file__).parent / f"{module}.py").read_text(encoding="utf-8")
    except (OSError, ValueError):
        return frozenset()
    return frozenset(_DEFINED.findall(text))


def _code_place(name: str, t: str, start: int) -> re.Match[str] | None:
    """`cli_secret:_scan`, `secretscan:refuse_if_secret:241`: a place in orch's own code, as its logs name
    it (ORCH-6745). Only a function orch really has in that module, written right after the colon. None too
    when a value may follow: the function's name is a label itself (`runtoken:ticket_key: <value>`), or one
    of the next three words looks like a value (`cli_secret:_scan <value>`)."""
    from orch import phone_view

    module = name.removeprefix("orch.").removesuffix(".py")
    if t[start - 1 : start] != ":" or module not in _own_modules():
        return None
    m = _PLACE_VALUE.match(t, start)
    if m is None or m.group(1) not in _defined_in(module):
        return None
    if phone_view.secret_name(m.group(1)) and _PLACE_LABEL.match(t, m.end()) is not None:
        return None
    after = t[m.end() :].split(None, 4)[:4]  # the first may be only the place's closing marks
    return None if any(_random_piece(w) or _value_word(w.strip("`'\"()[],.;:*=")) for w in after) else m


def _judge(t: str, hit, start: int, code: bool | str, before: str = "", test: bool = False) -> bool:
    """Is one `name: value` hit of the line t (the value at t[start:]) a secret? before: the line up to the
    secret name. test: the line is in a test file (is_test)."""
    name, sep = hit.group(1), hit.group(2).strip()
    if sep == ":" and _code_place(name, t, start) is not None:
        return False
    words = re.split(r"[_.-]+", re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name).lower())
    if words[-2:] == ["launch", "token"] and _LAUNCH_TOKEN.match(t, start + (t[start : start + 1] in "\"'`")):
        return False  # a one-time sign-in token (pagelaunch): single use, gone in minutes
    if code is not True and (rest := _after_quoted_label(t, start, before)) is not None:
        return _judge_bare_label(t[len(before) : start] + rest, before, code, test)
    if code is not True and (m := _KEY_COPY.match(t, len(before))) is not None and _key_copy(m):
        return False  # key: t.key || '': a reference
    if code is not True and sep == ":" and _judge_annotated(t, hit, start, code, before, test):
        return True
    if name.casefold() == "pass" and sep == ":":
        # a test result in a log: pass: 12, PASS: test_signin, PASS: the link opens. ORCH-2559: `pass:` or
        # `Pass:` that starts its line is the short form of password, a label as `password:` is, and its
        # words get that rule below (`pass: Sunshine for root`). PASS in capitals is the mark a test runner
        # prints, and after words it is a sentence (`One pass: clean up by exact path`).
        runner = name == "PASS"
        label = not runner and not before.strip(_LINE_START)
        w = None if label else _THREE_WORDS.match(t, start)
        if _PASS_RESULT.match(t, start) or (w is not None and not _pass_value(w.group(1), runner)):
            return False
        first = t[start:].split(None, 1)[:1]
        if runner and first and _result_call(first[0]) and not _pass_value(first[0], True):
            return False  # `PASS: foo()`, `PASS: foo() works`: a result line of one or two words (ORCH-2571)
    if (
        code is not True
        and t[start - 1 : start] == ":"
        and _CODE_FILE.search(name)
        and _LINE_REF.match(t, start)
    ):
        return False  # secretrun.py:412 in a note: a line of a program file (ORCH-6067)
    if sep == ":" and _PSEUDO.match(t, start) is not None:
        return False  # `.pin::after{`, `.pin.merged::after`: a selector's pseudo element or a path, no value
    if code is True:
        q = _open_quote(before, hit.group(2))  # the name is inside a string (ORCH-2573)
        inner = t[start:].split(q, 1)[0].strip() if q is not None and q in t[start:] else None
        if inner is not None and _STRING_INSIDE.fullmatch(inner) is not None:  # "mini_session=" then code
            if not inner or _REF_AT.match(inner) is not None:
                return False  # f"token={tok}", "token=${T}": a reference
            # "password=hunter2", "API_TOKEN='x'" are values (strong names); after other names
            # (`foreign_keys=ON`, `&sid=abc`) only a random-looking piece counts, as before
            return _random_piece(inner) or (_strong_name(name) and _secret_text(_unquoted(inner), name, test))
        return _literal(t[start:], name=name, test=test, lenient=True)
    if _lambda_value(t, start):
        return True
    if sep == "=" and t.startswith("=", start) and _quoted_word_compare(t, start, before, code == FENCED):
        # `e.key === 'Escape'` quoted in a text or a ```js block: a comparison with a quoted literal, judged
        # as a code file judges it (after a password or token name the literal counts, ORCH-2597; ORCH-3206).
        # Only quoted code (backticks, a fenced block) and a literal of plain letters (a key or state name);
        # prose, a bare word, or a literal with digits or other marks keeps the text rule.
        return _literal(t[start:], name=name, test=test, lenient=True)
    if not _password_name(name) and _dummy_digit(t[start:]):
        return False  # session=1, token=0: a flag or a count (ORCH-5205)
    if words[-1] in ("cookie", "cookies") and _dummy_cookie(t[start:]):
        return False  # document.cookie='kept=1; path=/': a cookie text with no value in it (ORCH-5205)
    bold = _BOLD_END.match(t, start)
    if bold is not None and not _kv_shape(t[:start] + " " + t[bold.end() :], code, test):
        return False  # no value without the bold marks: none with them
    amount = _AMOUNT.match(t, start) if words[-1] == "tokens" else None
    if amount is not None and not _random_piece(t[amount.end() :]):
        return False
    if sep == "=" and _DECLARED.search(before) and not _strong_name(name) and _STR_START.match(t, start):
        return _literal(t[start:], name=name, test=test, lenient=True)
    if before.endswith("${"):  # `: "${API_TOKEN:=changeme}"`: the name of a reference, judged as one
        return _value_shape(t[len(before) - 2 :])
    if _password_name(name) and _file_name(_unquoted((hit.group(3).split() or [""])[0])):
        return True  # ORCH-4774: `password: sunny-beach-2024.png`: after a password word this is a value
    if code == FENCED or _quoted_code(before, t[start:]):
        return _text_code_value(t[start:])
    value = hit.group(3)
    if _REF_AT.match(t, start) is not None:  # $(cat .token), <secret from the portal>: the whole reference
        value = t[start:]
    if _DOUBLED.match(t, start) is not None:  # an empty pair before the value: it goes on after the pair
        value = t[start:]
    prose = value
    if (m := _TRIPLE.match(t, start)) is not None:  # three quotes: the value is the text they hold
        value = prose = t[start:]
        end = _triple_end(t, m.group(1), m.end())
        held = t[m.end() : end].strip() if end >= 0 else ""
        if _PLAIN_WORDS.fullmatch(held) is not None and _LETTER_RUN.search(held) is None:
            # `token: """The token of the person."""`: three or more plain words (a docstring) get the
            # prose rule below as if the quotes were not there; a digit or a mark in them and they are a value
            prose = held
    words_after = prose.split()
    if sep == ":" and len(words_after) >= 3 and _quoted(prose.strip()) is None:
        from orch import phone_view

        # ORCH-2544: only words that start with a plain word are prose; a value followed by words is a value
        password = phone_view._PASSWORD_WORD.search(phone_view._last_word(name)) is not None
        # ORCH-2531: an Authorization scheme (`Reader <token>" x`) is read past, as _value_shape does: the
        # word after it decides. `token: token is read from the file` stays prose.
        scheme = not password and _AUTH_SCHEME.fullmatch(words_after[0]) is not None
        if scheme and _value_word(words_after[1], False, words_after[2]):
            return _value_shape(value)
        if not _value_word(words_after[0], password, words_after[1]):
            if not password:
                return False  # words after a label that is no password word: prose (api_key: read from X)
            if not _PROSE_WORDS.isdisjoint(w.lower() for w in words_after):
                return False  # a sentence (Password: shown in the log once), not a passphrase of random words
    if test and _strong_name(name) and _test_word_value(_unquoted(value)):
        return False  # MINI_SECRET=e2e-secret in a test script (ORCH-2573)
    if sep == ":" and (q := _quoted(t[start:])) is not None and _quoted_phrase(q[0], name):
        # `Session: 'Turn on' is one click`: a button's name, not a value (ORCH-3760). The line is
        # judged as if the quotes were not there, so quotes never make a value pass that would count bare
        # (`Session: 'sid <random letters>'`, `Authorization: 'OAuth <random letters>'` still count).
        return _kv_shape(t[:start] + q[0] + q[1], code, test)
    return _value_shape(value)


def _quoted_phrase(c: str, name: str) -> bool:
    """Is the quoted text c after the label `name` a phrase of plain words (a button, a label)? A key is one
    run, so two or more plain words are a phrase; after a password word or a name that only ever holds a
    secret (token, secret, api key: _strong_name) a phrase can still be a passphrase and keeps counting."""
    c = c.strip()
    return (
        len(c.split()) >= 2
        and not _strong_name(name)
        and _AUTH_SCHEME.match(c) is None
        and _word_text(c)
        and not _random_piece(c)
    )


def _kv_shape(t: str, code: bool | str = False, test: bool = False) -> bool:
    """Does a line hold a secret name whose value has a value's shape (_judge)? Each secret name is looked
    at; the scan goes on inside a value that is none (`f(secret: &[u8], token: "x")`)."""
    return _kv_value_at(t, code, test) is not None


def _kv_value_at(t: str, code: bool | str = False, test: bool = False) -> int | None:
    """Where the value of the first secret name that _kv_shape counts starts in t, or None; -1 when the line
    holds too many secret names to judge one by one (it counts, fail closed, with no place)."""
    from orch import phone_view

    pos = 0
    for _ in range(_MAX_HEADS):
        hit = next(phone_view._SECRET_KV._hits(t[pos:]), None)
        if hit is None:
            return None
        start = hit.end() - len(hit.group(3))  # where the value starts, in t[pos:]
        if _judge(t, hit, pos + start, code, t[: pos + hit.start()], test):
            return pos + start
        # ${API_TOKEN:-}, auth::Token: no new name inside a reference or a quoted type
        ref = None if code is True else _REF_AT.match(t, pos + start) or _CODE_TYPE.match(t, pos + start)
        # a code place is one thing: its function's name and line number are no `name: value` of their own
        ref = _code_place(hit.group(1), t, pos + start) or ref
        pos = ref.end() if ref is not None else pos + max(start, 1)
    return -1  # a line with that many secret names is not judged one by one: it counts (fail closed)


# ORCH-2573 (Fernscout's public app, tests/fixtures/fsmini): in a code file a secret name is often a
# plain word of the program (`credentials: 'same-origin'`, `const KEY = 'fernscout-mini'`,
# `authStep = 'start'`, `json!({"token": "nope"})`, `.forKey: "lastUpload"`). A key or token is one random
# run of letters and digits, never plain words. So a quoted literal in code counts when it has a
# random-looking piece (_looks_secret), or is one run that is no plain-word name (_word_text: `"hunter2"`,
# `"abc123"`). After a password word (password, secret, pin) letters alone can be a password: only a test
# file's test value passes there (`secret: Some("test-secret")` in tests.rs). Only the value's own
# expression is read, so a minified line's next statement or the code between two strings is no value.
_WORD_TEXT = re.compile(
    r"[A-Za-z]++(?:[-_. /:]++[A-Za-z]++)*(?:[-_.:][A-Za-z]{0,3}+\d{1,4}+)?+"
)  # len checked first
_TEST_VALUE = re.compile(r"[A-Za-z0-9]{1,12}+(?:[-_.][A-Za-z0-9]{1,12}+){0,3}+")  # e2e-secret, gps-test
_LETTER_RUN = re.compile(r"[A-Za-z]{24,}")  # no word is that long: a run of random letters
_MARKUP = re.compile(r"\s*+<[A-Za-z][\w:-]*+[\s/>].*>\s*+\Z", re.S)  # an element: <path d="..." />
_TEST_FILE_WORDS = frozenset(
    "test testing e2e mock fake dummy nope wrong".split()
)  # a test file's test value
_TEST_PATH = re.compile(
    r"(?i)(?:^|/)(?:tests?|__tests__|e2e)/|(?:^|/)(?:tests?|conftest)\.\w+\Z"
    r"|(?:^|/)(?:test|e2e)[-_][^/]*\Z|[._](?:test|tests|spec|e2e)\.\w+\Z|Tests?\.swift\Z"
)


def is_test(name: str | None) -> bool:
    """Is a file, by its path, a test (tests/, tests.rs, test_x.py, x_test.go, x.test.js, e2e-x.sh,
    XTests.swift)? `local-test.sh` is not: a bare `-test` names a setup, not a test."""
    return bool(name) and _TEST_PATH.search(str(name).replace("\\", "/")) is not None


def _password_name(name: str) -> bool:
    from orch import phone_view

    words = re.split(r"[_.\s-]+", re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name).lower().strip("_.-\"'`[]"))
    return any(phone_view._PASSWORD_WORD.search(w) is not None for w in words if w)


_STRONG_LAST = frozenset("token tokens secret secrets bearer apikey passphrase".split())
_STRONG_PAIRS = frozenset({("api", "key"), ("access", "key"), ("private", "key"), ("secret", "key")})


def _strong_name(name: str) -> bool:
    """A name that only ever holds a secret: a password word, or one ending in token, secret, api key, access
    key, private key (`apiKey`, `"token"`, `SYNC_TOKEN`). `key`, `credentials`, `authStep`, `session`, `sig`,
    `forKey` are names of many things: a plain word after them is a word."""
    if _password_name(name):
        return True
    words = [w for w in re.split(r"[_.\s-]+", re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name).lower()) if w]
    words = [w.strip("\"'`[]$") for w in words if w.strip("\"'`[]$")]
    return bool(words) and (words[-1] in _STRONG_LAST or tuple(words[-2:]) in _STRONG_PAIRS)


def _test_word_value(v: str) -> bool:
    """A test file's test value: short words, one of them a test word (test-secret, e2e-secret, gps-test)."""
    words = [w for w in re.split(r"[-_.]", v.lower()) if w]
    return _TEST_VALUE.fullmatch(v) is not None and not _TEST_FILE_WORDS.isdisjoint(words)


def _unquoted(value: str) -> str:
    v = value.strip().rstrip(",;\\").strip()
    return q[0] if (q := _quoted(v)) is not None else v


def _word_text(c: str) -> bool:
    """Plain words that name something (same-origin, ArrowRight, fernscout-mini-r2, api/auth/link), no key."""
    return len(c) <= 80 and _WORD_TEXT.fullmatch(c) is not None and _LETTER_RUN.search(c) is None


_PIECE = re.compile(r"[^\s.,;()\[\]{}<>\"'`]++")
_PATH_DATA = re.compile(r"(?=[^.]*\.)[-+.,\deEMmLlHhVvCcSsQqTtAaZz]++")  # SVG path data: 6.2c-.5-.1l-.3.5
_RUN_SPLIT = re.compile(r"[\s\"'`\\=]+")  # x2=\"15.42\": an attribute's name and value are two runs


def _random_piece(c: str) -> bool:
    """A random-looking run in a literal, between spaces or between dots and brackets. "28px 32px 28px" is
    three short runs; SVG path data (`6.2c-.5-.1-.9.1`, path letters, digits and dots) is no key."""
    runs = [w for w in _RUN_SPLIT.split(c) if w and _PATH_DATA.fullmatch(w) is None]
    runs = [p for w in runs for p in (w.split("/") if "://" in w else [w])]  # w3.org/2000/svg: path pieces
    return any(_looks_secret(w) for w in runs) or any(
        _looks_secret(w) for r in runs for w in _PIECE.findall(r)
    )


def _secret_text(c: str, name: str, test: bool) -> bool:
    """Is a quoted literal's content c, after the secret name `name`, a secret (see above)?"""
    if _random_piece(c):
        return True
    if (a := _AUTH_SCHEME.match(c)) is not None and a.end() < len(c):
        c = c[a.end() :]  # "Bearer abc123": the token after the scheme
    if _names_a_value(c) or _MARKUP.match(c) is not None:
        return False  # a placeholder, a name, or markup (`"map-pin": "<path d=...>"`, icons.js)
    if _strong_name(name):  # after token, secret, api key, a password word: only a test file's test value
        if test and ((len(c) == 1 and c.isalpha()) or _test_word_value(c)):
            return False
        # a token in a test (`&token=abc123`) is short; a password word keeps letters and digits a value
        return not (test and not _password_name(name) and len(c) < 12 and c.isalnum())
    if any(ch.isspace() for ch in c.strip()):
        return False  # words, markup or a style (`<path d="M7 7h10">`): a key is one run
    return not _word_text(c)


def _strings(v: str) -> list[str]:
    """The contents of the quoted strings in v, each read to its own closing quote (not the code between)."""
    out, pos = [], 0
    while (m := _QUOTED.search(v, pos)) is not None:
        out.append(m.group(2))
        pos = m.end() + (1 if v[m.end() : m.end() + 1] == m.group(1) else 0)
    return out


def _expr(v: str) -> str:
    """The value's own expression: up to a `,` or `;` outside brackets and strings, or a bracket it did not
    open (`!0,className:""}...` of a minified line ends at the `,`)."""
    depth, quote, i = 0, "", 0
    while i < len(v):
        c = v[i]
        if quote:
            if c == "\\":
                i += 1
            elif c == quote:
                quote = ""
        elif c in "\"'`":
            quote = c
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth < 0:
                return v[:i]
        elif c in ",;" and depth == 0:
            return v[:i]
        i += 1
    return v


# `.pin::after{`, `a::before,`: a CSS pseudo element (letters, then a selector's next character)
_PSEUDO = re.compile(r":[A-Za-z][A-Za-z-]*+(?=[\s{,:(.)>+~\[])")
_STRING_INSIDE = re.compile(r"[^\s(){};]{0,200}+")  # a quote count of minified code misleads: then it is code


def _open_quote(before: str, sep: str) -> str | None:
    """The quote of the string the name sits in (`strip_prefix("mini_session=")`, `"password=x"`), or None.
    Not when a quote stands between the name and its separator (`{"token": "x"}` closed the name's string)."""
    if any(c in sep for c in "\"'`"):
        return None
    for q in ('"', "'", "`"):
        if (before.count(q) - before.count("\\" + q)) % 2 == 1:
            return q
    return None


_JOINED = re.compile(r"\s*+\+\s*+(?=[\"'`])")  # `+` and the next literal: "" + "x"
# pending, expired, missing: one plain lower-case word. 16 letters or five consonants in a row are no word a
# program names a state with: an app password is 16 lower-case letters, a random run has no vowels to speak of
_STATE_WORD = re.compile(r"(?![a-z]*[^aeiouy]{5})[a-z]{2,15}+")


def _compared(value: str) -> list[str]:
    """The literals a name is compared with: the first one of the expression, each one joined to it with `+`
    (`== "" + "x"`, ORCH-2720: an empty first literal hid the rest), and the whole they make."""
    m = _QUOTED.search(value)
    if m is None:
        return []
    out = []
    while m is not None:
        out.append(m.group(2))
        end = m.end() + (1 if value[m.end() : m.end() + 1] == m.group(1) else 0)
        j = _JOINED.match(value, end)
        m = _QUOTED.match(value, j.end()) if j is not None else None
    return out if len(out) == 1 else [*out, "".join(out)]


def _state_word(c: str, name: str) -> bool:
    """A token compared with one plain lower-case word (`token === 'pending'`, `== "expired"`, ORCH-2720): a
    state the program names, no token is one. After a password word it stays a value (`password == "x"`)."""
    return not _password_name(name) and _STATE_WORD.fullmatch(c) is not None


# Read comparisons as code tokens, so a method name or punctuation cannot become part of the secret name.
_COMPARE_TOKENS = re.compile(
    r"//[^\n]*|/\*[\s\S]*?\*/|\#[^\n]*|" + _STR + r"(?:\\.|(?!\1)[^\\\n])*\1\#*|"
    r"[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*|===|!==|==|!=|=>|[^\s]"
)
_COMPARE_METHODS = frozenset({"equals", "startswith", "startsWith", "starts_with"})


def _comparison_lines(text: str, test: bool) -> set[int]:
    """Additional comparisons, including Rust match patterns; only their literal operands count.

    Tokens keep quoted text and comments opaque. A brace stack confines Rust patterns to the match's
    own arms, so a nested match or a literal in an arm's result is not compared with the outer name.
    """
    tokens = [m for m in _COMPARE_TOKENS.finditer(text) if not m.group().startswith(("//", "/*", "#"))]
    found = set()
    braces: list[tuple[str | None, int, bool]] = []
    depth = 0
    pending = None

    def judge(name: str, m, prefix: bool = False) -> None:
        if _STR_START.match(m.group()) and _strong_name(name):
            # Short protocol prefixes (orn_, whsec_, s.) are incomplete values, not credentials.
            content = _compared(m.group())[0]
            if m.group().lower().startswith(("f", "$", "`")):
                content = re.sub(r"\{[A-Za-z_]\w*(?:\[['\"]\w+['\"]\]|\.\w+)*\}", "", content)
            if prefix and re.fullmatch(r"[A-Za-z]{1,10}[_.]+", content):
                return
            if any(
                c.strip() and not _state_word(c, name) and _secret_text(c, name, test)
                for c in _compared(m.group())
            ):
                found.add(text.count("\n", 0, m.start()) + 1)

    for i, m in enumerate(tokens):
        t = m.group()
        prev = tokens[i - 1].group() if i else ""
        if t in {"==", "===", "!=", "!=="} and i and i + 1 < len(tokens):
            judge(prev, tokens[i + 1])
            judge(tokens[i + 1].group(), tokens[i - 1])
        if t == "(" and i and i + 1 < len(tokens):
            name, _, method = prev.rpartition(".")
            if method in _COMPARE_METHODS:
                judge(name, tokens[i + 1], prefix=method != "equals")
        if t in {"(", "["}:
            depth += 1
        elif t in {")", "]"}:
            depth = max(0, depth - 1)
        if t == "match" and i + 2 < len(tokens):
            candidate = tokens[i + 1].group()
            if tokens[i + 2].group() == "{" or candidate.endswith(".as_str"):
                pending = candidate.removesuffix(".as_str")
        elif t == "{":
            braces.append((pending, depth, bool(pending)))
            pending = None
        elif t == "}":
            if braces:
                braces.pop()
        elif braces and braces[-1][0]:
            name, level, arm = braces[-1]
            if t == "=>" and depth == level:
                braces[-1] = (name, level, False)
            elif t == "," and depth == level:
                braces[-1] = (name, level, True)
            elif arm:
                judge(name, m)
    return found


def _literal(
    value: str, typed: bool = True, *, name: str = "", test: bool = False, lenient: bool = False
) -> bool:
    """Is the code after a secret name's separator a literal secret (see CODE_SUFFIXES)? A type followed by a
    default or a value is read past the type: `token: str = "x"`, `const SECRET: &str = "x";`. lenient (a code
    file, ORCH-2573): only the value's own expression is read (_expr), a comparison is no value, and a quoted
    literal counts only with a secret's content (_secret_text)."""
    if lenient:
        if any(_random_piece(c) for c in _strings(value)):
            return True  # a random-looking literal anywhere after the name, as before (also `/* , */ "x9.."`)
        value = _expr(value)
        if value.lstrip().startswith("="):  # e.key === 'ArrowRight', authStep == 'code': a comparison
            # after a password or token name the compared literal is judged as an assigned one (ORCH-2597)
            return _strong_name(name) and any(
                c.strip() and not _state_word(c, name) and _secret_text(c, name, test)
                for c in _compared(value)
            )
    again = {"name": name, "test": test, "lenient": lenient}
    if typed and (m := _TYPED_VALUE.match(value)) is not None and _literal(value[m.end() :], False, **again):
        return True
    v = value[_OPENERS.match(value).end() :]
    if (w := _WRAP.match(v)) is not None:
        v = v[w.end() :]  # String::from("x"), Some("x"), SecretString::new("x"): the literal inside
    if (q := _STR_START.match(v)) is not None:
        rest = v[q.end() :]
        quote = q.group(1)
        if rest.startswith(quote) and not rest.startswith(quote * 2):  # "" is no value; """x and "" + "x" are
            return _EMPTY_END.match(rest, 1) is None
        lit = _quoted(v)
        if lit is not None and _AUTH_SCHEME.fullmatch(lit[0]):  # "Bearer " + token: only a literal after it
            if lenient:
                return any(_secret_text(c, name, test) for c in _strings(lit[1]))
            return any(_looks_secret(m.group(2)) or _literal(m.group(0)) for m in _QUOTED.finditer(lit[1]))
        if lit is not None and _names_a_value(lit[0]):  # "FERN_API_TOKEN", "${API_TOKEN}", "<your-token>"
            after = lit[1].lstrip()
            if after.startswith(","):  # a list: the next item is judged too
                return _literal(after[1:], False, **again)
            return _EMPTY_END.match(after) is None
        if lenient:  # "same-origin", "fernscout-mini", "test-secret" in tests.rs; then "" + "hunter2"
            return lit is None or any(_secret_text(c, name, test) for c in [lit[0], *_strings(lit[1])])
        return True
    if lenient:  # env("X") ?? "fallback", unwrap_or("x"): the fallback's content; a random literal anywhere
        fb = _FALLBACK.search(v)
        if fb is not None and any(_secret_text(c, name, test) for c in _strings(v[fb.end() - 1 :])[:1]):
            return True
        if any(_random_piece(c) for c in _strings(v)):
            return True
    elif _FALLBACK.search(v) is not None or any(_looks_secret(m.group(2)) for m in _QUOTED.finditer(v)):
        return (
            True  # env("X") ?? "fallback", unwrap_or("x"), or a random-looking literal anywhere in the code
        )
    if (ident := _IDENT.match(v)) is not None and _CODE_NEXT.match(v, ident.end()):
        return False  # make_token(...), std::env::var, state.secret, Option<String>, args[0]
    bare = _BARE.match(v)
    return bare is not None and _looks_secret(bare.group(0))


_URL_MASK = re.compile(r"(?i)x{1,8}|\*{1,8}|\.{3}|…")
_URL_WORD = re.compile(r"(?i)pass(?:word)?")
_URL_EXAMPLE_HOST = re.compile(r"(?i)(?:host|hostname|server|your[-_.]\w+|[\w.-]*example[\w.-]*)(?![\w.-])")


_URL_RX = dict(PATTERNS)["password-in-url"]


def _url_placeholder(text: str, m) -> bool:
    """Is the password of a matched `scheme://user:password@host` a placeholder: a mask (xxx, ***), a
    reference (<password>, ${DB_PASSWORD}, $PW), or the word pass/password before a placeholder host
    (`smtps://user:pass@host`, `u:password@mail.example.org`)? `app:password@db.internal` still counts."""
    pw = m.group(0)[:-1].split("://", 1)[1].split(":", 1)[1]
    if _URL_MASK.fullmatch(pw) is not None or (_REF.fullmatch(pw) is not None and _names_a_value(pw)):
        return True
    return _URL_WORD.fullmatch(pw) is not None and _URL_EXAMPLE_HOST.match(text, m.end()) is not None


_DOC_LINE = re.compile(r"[ \t]*+(?:///|//!)")
_DOC_OPEN = re.compile(r"[ \t]*+/\*[*!](?!/)")


def doc_comment_lines(lines: list[str]) -> set[int]:
    """The line numbers (from 1) of the doc comments of a code file: `///`, `//!` and a `/** ... */` or
    `/*! ... */` block (ORCH-2518). They describe the code (`/// Expects Authorization: Bearer <token>`).
    A block counts only when it is closed: an opening `/**` with no `*/` after it is no comment (in Python
    or Ruby it never was one), and the lines after it are read as the code they are (ORCH-2571)."""
    doc: set[int] = set()
    block: list[int] = []  # the lines of the block that is open now; kept only once its `*/` is read
    inside = False
    for n, raw in enumerate(lines, 1):
        if inside or _DOC_OPEN.match(raw) is not None:
            body = raw if inside else raw.lstrip()[3:]
            inside = "*/" not in body
            if inside:
                block.append(n)
                continue
            doc.update(block)
            block = []
            if not body.split("*/", 1)[1].strip():  # code after the `*/`: the line is scanned
                doc.add(n)
        elif _DOC_LINE.match(raw) is not None:
            doc.add(n)
    return doc


def find(
    text: str,
    root: Path | None = None,
    *,
    strict: bool = True,
    labels: bool = True,
    code: bool = False,
    shape: bool = False,
    test: bool = False,
    markup: bool = False,
    style: bool = False,
    program: bool = False,
) -> list[dict]:
    """[{kind, line}] (line from 1, one entry per kind and line), in text order. Pattern kinds first, then any
    other line the phone view's scrub would change (key=value, spaced values, flag values), then lines that
    hold a stored key value of the workspace (`root`). A stored-key check that cannot run reports `stored-key`
    on line 1 (fail closed) when `strict`. With strict=False (sends: relay, publish) only that comparison is
    skipped, with a visible note (note_skipped); every other detector still runs and blocks. With labels=False
    the line scrub (key=value, spaced values, flag values) is skipped: only for the raw bytes of a picture
    whose coded data was proven (picturedata), which then gets the full rules in its label_view (passes).
    With code=True (a file of program code in a file scan, is_code) a secret name counts only when its value
    is a literal (_literal). With shape=True (every file scan and every text saved or sent, ORCH-2511) a
    secret name counts only when its value has a value's shape (_value_shape). In a code file a doc comment
    line (doc_comment_lines) is documentation: only the token patterns and the stored-key check read it.
    With test=True (a test file, is_test) a password-named value of plain words with a test word in it is a
    test value (ORCH-2573). A web address whose password is a placeholder (`smtps://user:pass@host`) is none.
    With markup=True (a web page, is_markup) the text of an inline JavaScript <script> is read as code=True
    reads it, the rest of the page as before (script_parts, ORCH-3206). With style=True (a style sheet,
    is_style) its selectors are read with code=True, its declarations and comments as before (style_parts,
    ORCH-3452). Every other detector is unchanged.
    program=True only when a file NAME proves the text is program code: an unquoted name as the list item
    after a quoted secret option is then a variable (ORCH-5888). Never set from code=True alone, which
    callers also use for mixed text (challenger.hold_back), and never for a fenced block."""
    from orch import phone_view

    found: dict[tuple[int, str], None] = {}

    starts = [
        m.start() for m in re.finditer("\n", text)
    ]  # once: counting per match was quadratic (ORCH-3724)

    def line_of(pos: int) -> int:
        return bisect.bisect_left(starts, pos) + 1

    for kind, rx in PATTERNS:
        for m in rx.finditer(text):
            if kind == "password-in-url" and (shape or code) and _url_placeholder(text, m):
                continue  # smtps://user:pass@host:465 in a comment (ORCH-2573)
            found[(line_of(m.start()), kind)] = None
    flagged = {ln for ln, _ in found}
    # A line's verdict depends only on its own text: each distinct line is checked once (a big file of
    # repeated lines took minutes; ORCH-260).
    scrubbed: dict[tuple[str, bool], bool] = {}

    def line_hit(raw: str, as_code: bool | str = code) -> bool:
        hit = scrubbed.get((raw, as_code))
        if hit is None:
            forms = (raw, phone_view._clean_full(raw), unicodedata.normalize("NFKC", raw))
            if not (code or shape):
                forms = tuple(_without_key_copies(f) for f in forms)
            if code or shape:  # smtps://user:pass@host in a comment: a placeholder password (ORCH-2573)
                forms = tuple(
                    _URL_RX.sub(lambda m, f=f: "" if _url_placeholder(f, m) else m.group(0), f) for f in forms
                )
            if code or shape:  # ORCH-2499/2511: a secret name counts only with a value of a value's shape
                hit = any(
                    phone_view._scrub_text(f, kv=False, code=program and as_code is True) != f
                    or _kv_shape(f, as_code, test)
                    for f in dict.fromkeys(forms)
                )
            else:
                hit = any(phone_view._scrub_text(f) != f for f in dict.fromkeys(forms))
            scrubbed[(raw, as_code)] = hit
        return hit

    lines = text.split("\n") if labels else []
    # a closed ```rust block in a text is read as the code file would be (ORCH-2511)
    fenced = code_fence_lines(lines) if shape and not code else set()
    # ORCH-2518: a doc comment of a code file describes the code (`/// Authorization: Bearer <token>`,
    # `/// --token <token>`): only the token patterns above and the stored-key check below read it
    flagged |= doc_comment_lines(lines) if code else set()
    if code and labels:
        for n in _comparison_lines(text, test) - flagged:
            found[(n, "secret-value")] = None
    scripts = script_parts(lines) if markup and not code else style_parts(lines) if style and not code else {}
    for n, raw in enumerate(lines, 1):
        if n in flagged:
            continue
        if n in scripts:  # a page's script code or a style sheet's selector is read as code (ORCH-3206/3452)
            hit = any(line_hit(piece, as_code) for piece, as_code in scripts[n])
        else:
            hit = line_hit(raw, FENCED if n in fenced else code)
        if hit:
            found[(n, "secret-value")] = None
    # A label alone on its line, the value on the next one (#1532): read as one line, reported on the value's
    # line. Only a label-only line, so prose that ends in a label word and a colon is no label (#2543).
    for n, raw in enumerate(lines[:-1], 1):
        if (n, "secret-value") in found or (n + 1, "secret-value") in found or {n, n + 1} & flagged:
            continue
        nxt = _BULLET.sub("", lines[n].strip(), count=1)  # a list item is read without its bullet
        if nxt and not nxt.startswith(("```", "~~~")) and _LABEL_LINE.fullmatch(raw) is not None:
            if line_hit(raw.rstrip() + " " + nxt):
                found[(n + 1, "secret-value")] = None
    # ORCH-5604: three quotes that open a block after a secret name (`password = """`), the value below:
    # each line of the block, up to its closing quotes, is read as one closed text on the name's line and
    # reported on its own line. Blank lines and a placeholder line before the value do not end the block,
    # and there is no cap on its length: a block is read once, the scan goes on after it.
    # A block is judged against its name, separator and quotes only (of a name over 80 characters the end
    # that is a secret name too, so the work per line stays small), and what follows its closing quotes on
    # their line can open the next one.
    n, tail = 0, None
    while (code or shape) and (tail is not None or n < len(lines) - 1):
        if tail is None:
            n += 1
            raw = lines[n - 1]
        else:
            raw, tail = tail, None
        if '"""' not in raw and "'''" not in raw:
            continue
        o = _TRIPLE_OPEN.search(raw)
        if o is None or n in flagged or not phone_view.secret_name(o.group(1)):
            continue
        name = o.group(1)
        if len(name) > 80:
            name = next((p for p in (name[-80:], name[:80]) if phone_view.secret_name(p)), "")
        head = name + raw[o.end(1) : o.end(2)]
        while n < len(lines):
            n += 1
            end = _triple_end(lines[n - 1], o.group(2))
            held = (lines[n - 1] if end < 0 else lines[n - 1][:end]).strip().rstrip("\\").strip()
            if held and n not in flagged and (n, "secret-value") not in found:
                # no end of a long name is a secret name: every line that names no value counts
                if (
                    line_hit(head + held + o.group(2), FENCED if n in fenced else code)
                    if name
                    else not _names_a_value(held)
                ):
                    found[(n, "secret-value")] = None
            if end >= 0:
                tail = lines[n - 1][end + 3 :]
                break
    # the value on the next line (ORCH-2499), read as one line, reported on the value's line; in a web page
    # the script code at the end of one line and at the start of the next (a tag may stand before or after it)
    if code or scripts:
        for n, raw in enumerate(lines[:-1], 1):
            if (n, "secret-value") in found or (n + 1, "secret-value") in found or {n, n + 1} & flagged:
                continue
            nxt = lines[n].strip()
            if not code:
                here, there = scripts.get(n), scripts.get(n + 1)
                if not (here and there and here[-1][1] and there[0][1]):
                    continue
                raw, nxt = here[-1][0], there[0][0].strip()
            d = _DANGLING.search(raw)
            if d is not None and nxt and phone_view.secret_name(d.group(1)):
                if _kv_shape(raw.rstrip().rstrip("\\") + " " + nxt, code=True, test=test):
                    found[(n + 1, "secret-value")] = None
    if root is not None:
        from orch import phone_results

        h = phone_results.value_hider(root)
        if h is None:
            if strict:
                found[(1, "keys-unreadable")] = None  # fail closed, own kind: the reason, never "secret"
            else:
                note_skipped(root)
        else:
            try:
                hidden: dict[str, bool] = {}
                for n, raw in enumerate(text.split("\n"), 1):
                    hit = hidden.get(raw)
                    if hit is None:
                        bare = raw.replace("\r", "")
                        hit = hidden[raw] = h.hide_text(raw) != raw or h.hide_text(bare) != bare
                    if hit:
                        found[(n, "stored-key")] = None
                if not any(k == "stored-key" for _, k in found) and h.hide_text(text) != text:
                    found[(1, "stored-key")] = None  # a value that spans lines
            except Exception:  # noqa: BLE001 - never a pass
                found[(1, "stored-key")] = None
    return [{"kind": k, "line": ln} for (ln, k) in sorted(found)]


_PROSE_SUFFIXES = frozenset(".md .markdown .rst".split())
_HUNK = re.compile(r"@@ -\d{1,9}(?:,(\d{1,9}))? \+\d{1,9}(?:,(\d{1,9}))? @@")
# a page's tag on one line, not a script's: `<div data-key="start-line" class="menu">`
_TAG = re.compile(r"<(?!/?script\b)[A-Za-z](?:[^<>\"']|\"[^\"]*+\"|'[^']*+')*+>", re.I)
_TAG_ATTR = re.compile(r"""(?<![^\s"'<>/=])[^\s"'<>/=]++\s*+=\s*+(?:"[^"]*+"|'[^']*+'|[^\s"'<>]++)""")
# a web address in a text whose value is left out: `/inbox/<id>?token=whk_…&name=…`
_LEFT_OUT = re.compile(r"[?&][\w-]{1,40}+=(?:[A-Za-z]{1,8}_)?(?:…|\.\.\.)(?=[&`'\")\s]|\Z)")


_DIFF_START = re.compile(r"^diff --git ", re.M)
# the lines git writes around the hunks; every other line outside a hunk is somebody's text
_DIFF_HEADER = re.compile(
    r"diff --git |index [0-9a-f]|--- |\+\+\+ |@@ |(?:new|deleted) file mode |(?:old|new) mode "
    r"|similarity index |(?:rename|copy) (?:from|to) |Binary files "
)


def diff_text(data: bytes) -> str | None:
    """data as text when it is plain UTF-8 holding a git diff, else None: what find_in_diff reads."""
    if b"\0" in data:  # binary, packed or UTF-16: the scan of file bytes reads those
        return None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return text if _DIFF_START.search(text) else None


def find_in_diff(diff: str, root: Path | None = None, *, whole: bool = False) -> list[dict]:
    """find() for a git diff that goes to a reviewer, lines counted in the diff (ORCH-5039). The token
    patterns and the stored keys read every line. The guess by name and value (`password: x`) reads each hunk
    as a file scan reads its file (is_code, is_markup, is_style by the name): in code, pages, style sheets and
    docs only the added and removed lines, in every other file (.env, YAML, JSON, shell) the unchanged ones
    too. The code of a test file (is_test) is left out: its passwords are made up. The attributes of a page's
    tags are read as code, as in a .vue file. The line of the file git shows behind a hunk's second @@ is
    read as the file's code too. A hunk is as long as its header says, so an added line that
    looks like a header stays a line of its file. Every other line (headers, commit marks, anything
    unreadable) is read as text.

    whole=True (`orch secret scan`, ORCH-5842): a test file is read as a file scan reads it (is_test) instead
    of left out, and text outside the hunks that git did not write keeps the strict rule for plain text."""
    found = {(f["line"], f["kind"]) for f in find(diff, root, labels=False, shape=True)}
    lines = diff.split("\n")

    def scan(part: list[int], name: str | None, marks: str = "", cut: int = 1) -> None:
        """part: line numbers in the diff; marks: the lines whose hits count (none given: all); cut: the
        +, - or blank in front of a hunk's line."""
        rows = [(n, _LEFT_OUT.sub("", lines[n - 1][cut:])) for n in part]
        ways = [(rows, is_code(name))]
        if is_markup(name):  # each attribute by itself: a page's long line holds many tags
            attrs = [(n, a) for n, t in rows for tag in _TAG.findall(t) for a in _TAG_ATTR.findall(tag)]
            # only what is read as an attribute leaves the text
            text_rows = [(n, _TAG.sub(lambda m: _TAG_ATTR.sub(" ", m.group()), t)) for n, t in rows]
            ways = [(text_rows, False), (attrs, True)]
        test = whole and bool(name) and is_test(name)
        for read, code in ways:
            text = "\n".join(t for _, t in read)
            for h in find(
                text,
                shape=True,
                code=code,
                program=is_code(name),
                test=test,
                markup=is_markup(name),
                style=is_style(name),
            ):
                n = read[h["line"] - 1][0]
                if not marks or lines[n - 1][:1] in marks:
                    found.add((n, h["kind"]))

    rest: list[int] = []
    name = None
    in_diff = not whole  # whole: a hunk-shaped line in the text before the diff opens nothing
    i = 0
    while i < len(lines):
        raw = lines[i]
        i += 1
        rest.append(i)
        if raw.startswith("diff --git "):
            name, in_diff = None, True
        elif raw.startswith(("--- ", "+++ ")) and raw[4:] != "/dev/null":
            # git ends a name with a blank by a tab and quotes one with umlauts
            name = raw[4:].rstrip("\r\t").strip('"')
        m = _HUNK.match(raw)
        if m is None or not in_diff:
            continue
        olds, news = (int(g) if g is not None else 1 for g in m.groups())
        if is_code(name):  # what git writes behind the second @@ is a line of the file too (ORCH-6457)
            scan([rest.pop()], name, cut=m.end())
        before: list[int] = []  # the file's old text
        after: list[int] = []  # and its new one
        while i < len(lines) and (olds > 0 or news > 0) and lines[i][:1] in ("+", "-", " ", "\\"):
            mark = lines[i][:1]
            i += 1
            olds -= mark in ("-", " ")
            news -= mark in ("+", " ")
            if mark in ("-", " "):
                before.append(i)
            if mark in ("+", " "):
                after.append(i)
        program = is_code(name) or is_markup(name) or is_style(name)
        if program or Path(name or "").suffix.lower() in _PROSE_SUFFIXES:
            if whole or not (is_code(name) and is_test(name)):
                scan(before, name, "-")
                scan(after, name, "+")
        else:
            scan(before, name)
            scan(after, name)
    scan(rest, None, cut=0)
    if whole:
        text_rows = [n for n in rest if not _DIFF_HEADER.match(lines[n - 1])]
        for h in find("\n".join(lines[n - 1] for n in text_rows), root):
            found.add((text_rows[h["line"] - 1], h["kind"]))
    return [{"kind": k, "line": ln} for ln, k in sorted(found)]


# the secret name right before a value: the name, a closing quote or bracket, the separator and an opening
# quote; or a flag and its blank (`--token x`). The separator is needed, so no piece of a value reads as one.
_NAME_BEFORE = re.compile(
    r"(?<![\w.-])([A-Za-z_][\w.-]{0,39})[\"'`\]\\]*\s*(?:=>|:=|[?+]?=|:)\s*[\"'`]?\Z"
    r"|(?<![\w.-])--?([A-Za-z_][\w.-]{0,39})\s+[\"'`]?\Z"
)


def place(text: str, hit: dict, *, code: bool = False, shape: bool = True, test: bool = False) -> str:
    """Where on its line a hit is, in plain words for a refusal, never the value (ORCH-3556): " at column 12"
    and, for a value after a secret name, ", after the name sessions". "" when the place cannot be told
    (the hit came from a cleaned or joined form of the line, a stored key, a line too full of names)."""
    lines = text.split("\n")
    if not 1 <= hit.get("line", 0) <= len(lines):
        return ""
    raw, kind, col = lines[hit["line"] - 1], hit.get("kind"), None
    try:
        rx = next((r for k, r in PATTERNS if k == kind and r.search(raw) is not None), None)
        if rx is not None:
            col = rx.search(raw).start()
        elif kind == "secret-value":
            from orch import phone_view

            raw = raw if code or shape else _without_key_copies(raw)
            at = _kv_value_at(raw, code, test) if (code or shape) else None
            if at is not None and at >= 0:
                col = at
            elif at is None:
                scrubbed = phone_view._scrub_text(raw, kv=not (code or shape))
                if scrubbed != raw:
                    col = next(
                        (i for i, (a, b) in enumerate(zip(raw, scrubbed, strict=False)) if a != b),
                        min(len(raw), len(scrubbed)),
                    )
    except Exception:  # noqa: BLE001 - the place is a help, the refusal stands without it
        return ""
    if col is None:
        return ""
    out = f" at column {col + 1}"
    if kind == "secret-value":
        try:
            from orch import phone_view

            m = _NAME_BEFORE.search(raw[:col])
            name = (m.group(1) or m.group(2)) if m is not None else ""
            if name and phone_view.secret_name(name) and not find(name, strict=False):
                out += f", after the name {name}"
        except Exception:  # noqa: BLE001 - the name is a help too
            pass
    return out


def refusal(found: list[dict], root: Path | None = None, text: str | None = None) -> str:
    """One sentence for the first hit. When the saved keys could not be compared, that comes first, with the
    core's reason and the way out (a moved folder names its command), never "a secret" for harmless text.
    With the scanned text the sentence also says where on the line the hit is (place)."""
    if any(f["kind"] == "keys-unreadable" for f in found):
        return unreadable_refusal(root)
    first = found[0]
    more = f" (and {len(found) - 1} more)" if len(found) > 1 else ""
    where = place(text, first, shape=False) if text is not None else ""
    return (
        f"The text has {WORDS.get(first['kind'], 'a secret')} on line {first['line']}{where}{more}. "
        "Remove it and try again."
    )


# Protocol fields that the wire needs and that are no content: only these top-level names are skipped, so a
# nested field called "token" or "key" is still scanned. Ids and hashes are NOT skipped (a secret put into an
# "id" is still a secret); they never look like one. Dict keys are scanned too.
_ALLOW_TOKEN = re.compile(r"ora_[A-Za-z0-9_-]{22}")  # the one-time allow token a delegate/start/allow carries
_ALLOW_FIELDS = {"allow_token", "token"}


def _leaves(doc, path: str = "", top: bool = True):
    """(field, text) for every string in a message body, nested ones too, and every dict key (named
    "field name", never by the key itself). The protocol fields above are skipped only in the OUTERMOST dict:
    a dict nested anywhere (also inside a list) is content."""
    if isinstance(doc, str):
        if doc:
            yield path or "text", doc
    elif isinstance(doc, dict):
        for k, v in doc.items():
            if top and k in _ALLOW_FIELDS and isinstance(v, str) and _ALLOW_TOKEN.fullmatch(v):
                continue  # the allow token sent on purpose; all else is scanned
            if isinstance(k, str) and k:
                yield f"{path}.field name" if path else "field name", k
            yield from _leaves(v, f"{path}.{k}" if path else str(k), False)
    elif isinstance(doc, (list, tuple)):
        for i, v in enumerate(doc, 1):  # the position from 1, for people: sources[2].lines (ORCH-2761)
            yield from _leaves(v, f"{path}[{i}]" if len(doc) > 1 else path, False)  # one item: no number


_POSITION = re.compile(r"\[(\d+)\]")


def _where(field: str) -> str:
    """Where in the body a hit is, in plain words, never the value: "its lines", or with a list position the
    item ("source 2 (its lines)", "fact 3", "item 2 of its checklist"), so a long list says which one."""
    pos = next(iter(reversed(list(_POSITION.finditer(field)))), None)  # the innermost list
    if pos is None:
        return f"its {field.split('.')[-1]}"
    name, n, rest = field[: pos.start()].split(".")[-1], pos.group(1), field[pos.end() :].lstrip(".")
    if len(name) > 1 and name.endswith("s"):
        item = f"{name[:-1]} {n}"  # sources -> source 2, facts -> fact 3
    else:
        item = f"item {n} of its {name}" if name else f"item {n}"
    return item + (f" (its {rest.split('.')[-1]})" if rest else "")


def _after(verb: str) -> str:
    return "Remove it and send again." if verb == "sent" else "Remove it and try again."


def _unreadable(what: str, verb: str, root: Path | None) -> Refused:
    why = keys_unreadable_reason(root)
    return Refused(f"orch could not compare the {what} with your saved keys, so nothing was {verb}: {why}")


def _unchecked(what: str, verb: str) -> Refused:
    """The check itself could not run. Marked (`unchecked`), so a caller that keeps what it could not send
    (the relay outbox) can tell "nothing was looked at, try again" from a secret that was found."""
    err = Refused(f"orch could not check the {what} for secrets, so nothing was {verb}. Try again.")
    err.unchecked = True
    return err


def _first_hit(found: list[dict]) -> dict | None:
    """A real hit before "keys unreadable": removing it is the first thing to do."""
    return next((f for f in found if f["kind"] != "keys-unreadable"), found[0] if found else None)


def refuse_if_secret_in(
    root: Path | None, body, what: str = "message", *, verb: str = "sent", strict: bool = False
) -> None:
    """R5.2: nothing leaves this machine (relay, publish) with a secret in it. The one scanner, run on every
    string of the body. A hit raises Refused with one sentence naming the kind and the field, never the value.
    Fails closed when the scan itself breaks. verb: what did not happen ("sent"; "saved" for evidence).
    strict (local evidence writes): saved keys that cannot be compared refuse too; only sends skip that
    comparison with a note (contracts/secrets.md)."""
    from orch import secretfields

    leaves = [*_leaves(body), *secretfields.named(body)]
    if not leaves:
        return
    starts: list[tuple[int, str]] = []  # (first line in the joined text, field)
    lines = 1
    parts = []
    for field, text in leaves:
        starts.append((lines, field))
        parts.append(text)
        lines += text.count("\n") + 1
    try:
        found = find("\n".join(parts), root, strict=strict, shape=True)
    except Exception:  # noqa: BLE001 - a scan that cannot run is never a pass
        raise _unchecked(what, verb) from None
    first = _first_hit(found)
    if first is None:
        return
    if first["kind"] == "keys-unreadable":
        raise _unreadable(what, verb, root)
    at, field = next((ln, f) for ln, f in reversed(starts) if ln <= first["line"])
    text = parts[starts.index((at, field))]
    line = f" on line {first['line'] - at + 1}" if "\n" in text else ""  # ORCH-2511: where it matched
    line += place(text, {**first, "line": first["line"] - at + 1})  # ORCH-3556: and where on the line
    more = f" (and {len(found) - 1} more)" if len(found) > 1 else ""
    kind = WORDS.get(first["kind"], "a secret")
    raise Refused(
        f"The {what} has {kind} in {_where(field)}{line}{more}, so nothing was {verb}. " + _after(verb)
    )


def passes(data: bytes) -> list[tuple[bytes, bool]]:
    """(bytes, labels) to scan for a file: the file with every rule; or, for a picture whose coded data is
    proven (picturedata: PNG, JPEG, GIF, WebP, HEIC/AVIF, found from the bytes; coded data spells a short
    label by chance in many screenshots, #1022, ORCH-3210), its label_view with every rule and the whole file
    with the token patterns and the stored-key check (labels=False). Any doubt about the picture: every byte,
    every rule (for a PNG), or the rules for bytes that are not text (_scan_bytes)."""
    from orch import picturedata

    view = picturedata.label_view(data)
    return [(data, True)] if view is None else [(view, True), (data, False)]


def _views(window: bytes):
    """Every reading of a window of bytes that could show a secret: UTF-8, Latin-1, and UTF-16 (either byte
    order, either alignment). No guessing which one the file "really" is: all of them are scanned."""
    yield window.decode("utf-8", "replace")
    if b"\0" in window:  # NULs dropped: ASCII inside UTF-32 at any alignment, NUL-padded database fields
        yield window.replace(b"\0", b"").decode("utf-8", "replace")
    yield window.decode("latin-1")
    for off in (0, 1):
        part = window[off : len(window) - ((len(window) - off) % 2)]
        yield part.decode("utf-16-le", "replace")
        yield part.decode("utf-16-be", "replace")


_UNPACK_DEPTH = 8  # a container still packed at this depth is refused, never passed unread (ORCH-5176)
# all unpacked bytes of one file; a bigger container is refused, not skipped
_UNPACK_LIMIT = 256 * 1024 * 1024


def _packing(data: bytes) -> str | None:
    """How the bytes are packed, by their first bytes: zip (docx and the like), gzip, bz2, xz, tar."""
    import io
    import zipfile

    if data[:2] == b"PK" and zipfile.is_zipfile(io.BytesIO(data)):
        return "zip"
    if data[:2] == b"\x1f\x8b":
        return "gzip"
    if data[:3] == b"BZh" and data[4:10] in (b"1AY&SY", b"\x17rE8P\x90"):  # a block, or an empty first part
        return "bz2"
    if data[:6] == b"\xfd7zXZ\x00":
        return "xz"
    if len(data) > 512 and data[257:262] == b"ustar":
        return "tar"
    return None


def _stream(g, limit: int) -> bytes:
    """What a gzip, bz2 or xz stream holds, at most limit + 1 bytes; of a cut-off or damaged one the part that
    can still be read (a log copied half way is a leak too)."""
    out = bytearray()
    try:
        while len(out) <= limit and (part := g.read1(min(1 << 20, limit + 1 - len(out)))):
            out += part
    except MemoryError:
        raise
    except Exception:  # noqa: BLE001 - the readable part is scanned
        pass
    return bytes(out)


def _rest_of(z, info, start: int) -> bytes:
    """What a broken zip entry still says after `start`, byte by byte up to the place it breaks at: a read in
    pieces loses the whole piece the break is in (at most 65536 bytes, the piece _unpacked reads)."""
    rest = bytearray()
    try:
        with z.open(info) as f:
            f._expected_crc = None
            f.read(start)
            f.MIN_READ_SIZE = 1
            while len(rest) < 65536 and (one := f.read(1)):
                rest += one
    except MemoryError:  # could not look inside: never a pass
        raise
    except Exception:  # noqa: BLE001 - locked, or the break itself
        pass
    return bytes(rest)


def _unpacked(data: bytes, budget: list[int], depth: int = 0):
    """The bytes themselves, then (zip, docx and the like, gzip, bz2, xz, tar) everything inside, nested up to
    _UNPACK_DEPTH levels: a secret inside a compressed stream is as much a leak as one in the clear (#915).
    Raises OverflowError when it is packed deeper or holds more than the budget."""
    import gzip
    import io
    import tarfile
    import zipfile

    yield data
    kind = _packing(data)
    if kind is None:
        return
    if depth >= _UNPACK_DEPTH:
        raise OverflowError("packed too deep")

    def take(chunk: bytes):
        budget[0] -= len(chunk)
        if budget[0] < 0:
            raise OverflowError("container too large")
        yield from _unpacked(chunk, budget, depth + 1)

    try:
        if kind == "zip":
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                for info in z.infolist():
                    if info.is_dir():
                        continue
                    if info.file_size > budget[0]:
                        raise OverflowError("container too large")
                    inside = bytearray()
                    try:
                        with z.open(info) as f:  # in pieces: an entry that lies about its size stays bounded
                            f._expected_crc = None  # a wrong checksum must not hide what the entry says
                            while piece := f.read(65536):
                                inside += piece
                                if len(inside) > budget[0]:
                                    raise OverflowError("container too large")
                    except (OverflowError, MemoryError):
                        raise
                    except Exception:  # noqa: BLE001 - one locked or broken file never hides the ones after it
                        inside += _rest_of(z, info, len(inside))  # up to the place it breaks at
                    yield from take(bytes(inside))
        elif kind == "gzip":
            with gzip.GzipFile(fileobj=io.BytesIO(data)) as g:
                chunk = _stream(g, budget[0])
            yield from take(chunk)
        elif kind == "bz2":
            import bz2

            with bz2.BZ2File(io.BytesIO(data)) as g:
                chunk = _stream(g, budget[0])
            yield from take(chunk)
        elif kind == "xz":
            import lzma

            with lzma.LZMAFile(io.BytesIO(data)) as g:
                chunk = _stream(g, budget[0])
            yield from take(chunk)
        else:
            with tarfile.open(fileobj=io.BytesIO(data)) as t:
                for m in t:
                    f = t.extractfile(m) if m.isfile() else None
                    if f is not None:
                        yield from take(f.read(budget[0] + 1))
    except (OverflowError, MemoryError, ImportError):  # could not look inside: never a pass
        raise
    except Exception:  # noqa: BLE001 - not a readable container after all: the bytes above were scanned
        return


def _is_container(blob: bytes) -> bool:
    """A zip or a tar that _unpacked opens, whose files fill it end to end: nothing before, between or after
    them (a tar may end in zero bytes), no zip comment, and all of it within the unpack budget. Only the
    index and headers are read, nothing is unpacked here (a zip bomb). Anything else keeps the stricter
    rule."""
    import io
    import struct
    import tarfile
    import zipfile

    try:
        if blob[:4] == b"PK\x03\x04" and zipfile.is_zipfile(io.BytesIO(blob)):
            with zipfile.ZipFile(io.BytesIO(blob)) as z:
                infos = sorted(z.infolist(), key=lambda i: i.header_offset)
                if z.comment or not infos or sum(i.file_size for i in infos) > _UNPACK_LIMIT:
                    return False
                at = 0
                for i in infos:
                    head = blob[i.header_offset : i.header_offset + 30]
                    if i.header_offset != at or len(head) < 30 or head[:4] != b"PK\x03\x04":
                        return False
                    name_len, extra_len = struct.unpack("<HH", head[26:30])
                    at = i.header_offset + 30 + name_len + extra_len + i.compress_size
                    if i.flag_bits & 0x08:  # a data descriptor after the data
                        at += 16 if blob[at : at + 4] == b"PK\x07\x08" else 12
                return at == z.start_dir and blob.rfind(b"PK\x05\x06") == len(blob) - 22  # end record last
        if len(blob) > 512 and blob[257:262] == b"ustar":
            with tarfile.open(fileobj=io.BytesIO(blob)) as t:
                members = t.getmembers()
                if not members or sum(m.size for m in members) > _UNPACK_LIMIT:
                    return False
                at = 0
                for m in members:
                    if m.offset != at:
                        return False
                    at = m.offset_data + (-(-m.size // 512) * 512 if m.isfile() else 0)
                return not blob[at:].strip(b"\x00")
    except Exception:  # noqa: BLE001 - not a readable container: the stricter rule
        return False
    return False


def _is_utf8_text(blob: bytes) -> bool:
    if b"\x00" in blob:
        return False
    try:
        blob.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


# Bytes that are not UTF-8 text (#997): random or compressed bytes read in every encoding spell a short label,
# a separator and a value by chance (about 1 in 4 files of 200 KB). The token patterns and the stored-key
# check still read every byte; the label rules read only what is text there: a whole line without control
# characters (a UTF-16 or Latin-1 text file), and inside any other line each run of at least TEXT_RUN
# printable ASCII characters (a string inside a program or a database, like `strings` shows them). A PNG keeps
# every rule on every byte outside its proven pixel runs (passes, #1022).
TEXT_RUN = 12
_NOT_TEXT = re.compile(r"[\x00-\x08\x0b\x0e-\x1a\x1c-\x1f\x7f\ufffd]")
_ASCII_RUN = re.compile(rf"[\x20-\x7e\t]{{{TEXT_RUN},}}")


# ORCH-4718: a video or sound file is coded data from end to end; a short piece between two line breaks in it
# is chance, never a line of text. The label rules read only its runs of TEXT_RUN plain characters.
_MEDIA_BRANDS = (b"\x1aE\xdf\xa3", b"OggS", b"ID3", b"fLaC")


def is_media(data: bytes) -> bool:
    """Is a file, by its first bytes, a video or sound file (MP4, MOV, WebM, MKV, AVI, WAV, OGG, MP3)?"""
    return (
        data[4:8] == b"ftyp"
        or data.startswith(_MEDIA_BRANDS)
        or (data[:4] == b"RIFF" and data[8:12] in (b"AVI ", b"WAVE"))
    )


def _text_lines(view: str, media: bool = False) -> str:
    out = []
    for line in view.split("\n"):
        if not media and _NOT_TEXT.search(line) is None:
            out.append(line)
        else:
            out += _ASCII_RUN.findall(line)
    return "\n".join(out)


def _scan_bytes(
    data: bytes,
    root: Path | None,
    strict: bool = False,
    code: bool = False,
    markup: bool = False,
    style: bool = False,
    test: bool = False,
) -> list[dict]:
    """The hits of the first window and reading that has any, lines counted from the file's start."""
    from orch import pngpixels

    step, overlap = MAX_BYTES, 65536
    assert step > 2 * overlap and (step - overlap) % 2 == 0  # windows advance, and keep their alignment
    scans = passes(data)
    for blob, labels in scans:
        picture = len(scans) > 1 or blob.startswith(pngpixels.MAGIC)  # a proven view: every rule
        text_only = labels and not picture and not _is_utf8_text(blob)
        # a zip or tar: its files are unpacked and read again as files (_unpacked), so the text runs of the
        # container itself get the value-shape rule every file gets (ORCH-4078); any other binary keeps the
        # stricter label rule
        media = text_only and is_media(blob)
        packed = media or (text_only and _is_container(blob))
        for start in range(0, max(len(blob), 1), step - overlap):
            for text in _views(blob[start : start + step]):
                if text_only:
                    found = find(text, root, strict=strict, labels=False) or find(
                        _text_lines(text, media), shape=packed
                    )
                else:
                    # a page's scripts and a sheet's selectors only in the first window: a later one may
                    # start inside a comment
                    found = find(
                        text,
                        root,
                        strict=strict,
                        labels=labels,
                        code=code,
                        program=code,
                        shape=True,
                        test=test,
                        markup=markup and not start,
                        style=style and not start,
                    )
                if found:
                    line0 = blob.count(b"\n", 0, start)
                    return [{**f, "line": f["line"] + line0} for f in found]
            if start + step >= len(blob):
                break
    return []


def scan_file(
    data: bytes,
    root: Path | None = None,
    *,
    name: str | None = None,
    strict: bool = False,
    test: bool = False,
) -> tuple[list[dict], bool]:
    """(hits, inside) for one file: the one scan every door uses for file bytes (relay sends, publish uploads,
    `orch secret scan`; R4.3, ORCH-3718). The file itself, then what is packed inside it (zip, docx and the
    like, gzip, bz2, xz, tar; nested, within one unpack budget), each in overlapping windows read in every
    encoding (_views). name picks the code, page, style sheet and test-file readings for the file itself,
    never for what is unpacked from it. inside: the hits are in a file packed inside. Raises when the scan
    cannot run (a container over the budget or packed too deep too): callers refuse, never pass."""
    for blob in _unpacked(data, [_UNPACK_LIMIT]):
        own = blob is data
        found = _scan_bytes(
            blob,
            root,
            strict,
            code=is_code(name) and own,
            markup=is_markup(name) and own,
            style=is_style(name) and own,
            test=test and own,
        )
        if found:
            return found, not own
    return [], False


def refuse_if_secret(
    data: bytes,
    what: str = "file",
    root: Path | None = None,
    *,
    verb: str = "sent",
    strict: bool = False,
    name: str | None = None,
) -> None:
    """The same scanner over a file about to be uploaded: the whole file, in overlapping windows, each window
    read in every encoding (_views) with the full find() including the stored-key check. A picture's proven
    data runs are kept from the label rules only (passes). A zip, gzip or tar is scanned inside as well.
    strict: as in refuse_if_secret_in. name: the file's name; a file of program code (is_code) is read with
    find(code=True), a web page (is_markup) with find(markup=True), a style sheet (is_style) with
    find(style=True), only the file itself, never what is
    unpacked from it. Every file is read with the
    value-shape rule (find(shape=True)). The refusal names the file and the line (ORCH-2511), never the
    value."""
    try:
        found, inside = scan_file(data, root, name=name, strict=strict)
    except OverflowError:
        raise Refused(
            f"The {what} is packed too deep or too big for orch to check it for secrets, so nothing was "
            f"{verb}. Unpack it and try again with the files inside."
        ) from None
    except Exception:  # noqa: BLE001 - a scan that cannot run is never a pass
        raise _unchecked(what, verb) from None
    first = _first_hit(found)
    if first is not None and first["kind"] == "keys-unreadable":
        raise _unreadable(what, verb, root)
    if first is not None:
        shown = Path(str(name)).name if name else ""
        label = f"The {what} {shown!r}" if shown and not find(shown, strict=False) else f"The {what}"
        where = f"in a file inside it on line {first['line']}" if inside else f"on line {first['line']}"
        if not inside:  # ORCH-3556: where on the line, read as the file was read
            where += place(data.decode("utf-8", "replace"), first, code=is_code(name))
        more = f" (and {len(found) - 1} more)" if len(found) > 1 else ""
        raise Refused(
            f"{label} has {WORDS.get(first['kind'], 'a secret')} {where}{more}, so nothing was {verb}. "
            + _after(verb)
        )
