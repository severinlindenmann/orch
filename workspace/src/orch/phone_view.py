"""The ticket snapshot the phone's ticket chat shows (message.schema.json `body.ticket_view`).

Built from the ticket file: title, status, tasks, the last 30 history lines in plain words, and
the proof marked for the phone (evidence with role result or check: files are uploaded as relay
blobs, URLs and PRs become links), artifacts named in questions, options, summary or description, and the
ticket's refs. Secrets are cut from display text before it leaves.

It rides on update texts to phones (result, failure, stopped, question) and, quietly (kind note,
never pushed), when a ticket the phone follows gets a new chat line or a new What I found: `sync` runs on
every relay inbox pull, at most once per DEBOUNCE seconds per ticket. A change of steps, status or the
running agent alone sends no full copy (ORCH-3535, B2): the light update (`sync_light`) tells status and
running, and the relay keeps only the newest quiet copy per ticket for the phone.
State: .orch/secrets/phone-views.json.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import time
import unicodedata
import urllib.parse
import zlib
from datetime import datetime
from pathlib import Path

from orch import history, net, phone_results, refs, runs, safefile, secretscan, ticketindex, tickets
from orch.errors import Refused
from orch.text import clean_untrusted

CAP = 16384  # the relay refuses a bigger ticket_view (compact UTF-8 JSON)
BUDGET = 15000  # what we aim for, a margin below the cap
SEND_KINDS = ("result", "failure", "stopped", "question")
PHONE_ROLES = ("result", "check")
DEBOUNCE = 20  # seconds between two quiet snapshots of one ticket
BLOB_DAYS = 30  # re-upload a cached blob after this (the relay deletes blobs after 90 days)
HISTORY = 30
ATTACHMENTS = 50
ARTIFACT_BYTES = 20 * 1024 * 1024
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".heic"}

_SECRET_PATTERNS = [rx for _, rx in secretscan.PATTERNS]  # the one list lives in secretscan.py
# The ONE list of secret-name words: the key=value pattern of redact/_has_secret and secret_name() (labels of
# phone results) are both built from it, so a word added here reaches both (tests/test_phone_results.py).
SECRET_NAME_WORDS = (
    "passw", "passphrase", "passcode", "secret", "token", "credential", "bearer", "signature", "auth",
    "authoriz", "api key", "access key", "private key", "db pass", "sessid", "sessionid",
)  # fmt: skip
# whole words only (not inside another word). A bare "pass" counts, and so does any word that ENDS in pass
# (SSHPASS, DBPASS, smtppass; bypass and compass over-redact, accepted); secret_name drops the known harmless
# test-result phrases first (Pass/Fail, pass rate, pass count).
SECRET_LABEL_WORDS = (
    "pass",
    "key",
    "keys",
    "pin",
    "pincode",
    "pwd",
    "pw",
    "otp",
    "totp",
    "cookie",
    "cookies",
    "session",
    "sessions",
    "sig",  # an Azure SAS signature (&sig=), as in the query parameter names
    "sid",  # connect.sid
)


def _words_rx(sep: str) -> str:
    """The alternation of SECRET_NAME_WORDS; a space inside a word is `sep`. `auth` leaves Author, Authored,
    Authoring and Authority alone (Authorization is the word `authoriz`)."""
    parts = []
    for w in SECRET_NAME_WORDS:
        rx = sep.join(re.escape(x) for x in w.split(" "))
        parts.append(rx + (r"(?!or)" if w == "auth" else ""))
    return "|".join(parts)


# `name: value`. The name is captured as a whole run of name characters (letters, digits, _ - .) and
# ONE predicate, secret_name() (NFKC, camelCase, _ - . split), decides whether it is a secret name;
# no second regex. A name that is not secret never swallows a pair in its value: the scan goes on
# right after its separator (Config: password=x, a=1,token=x, user=bob&secret=x). Linear: the
# lookbehind allows one start per run, the run is possessive, and the value is only matched for a
# secret name. Authorization: Bearer x takes scheme AND token.
# A quoted or subscripted name counts ({"password": x}, config['token'] = x, os.environ["DB_PASSWORD"] = x):
# one closing quote and one `]` may stand between the name and the separator (group 2 keeps them, so the
# text around stays); the quote may be escaped by any number of backslashes (JSON inside a JSON string,
# a logged request body: {\"password\":\"x\"}, {\\\"token\\\": x}). Separators: : = := ?= += => (Go, Make,
# PHP/Ruby/Perl). A `:` value (YAML, headers, `password: correct horse battery`) and any cookie value
# (Cookie: a=1; sessionid=x) is hidden to the end of its line; an `=` value is one token or one quoted string.
_KV_HEAD = re.compile(r"(?<![\w.-])([\w.-]++)((?:\\*+[\"'`])?\]?\s*+(?P<sep>=>|:=|[?+]?=|:)\s*+)")
_KV_VAL = re.compile(
    r"(?:(?:bearer|basic|token|digest)\s++)?"
    r"(?:\"(?:[^\"\\\n]|\\.)*+\"?|'(?:[^'\\\n]|\\.)*+'?|`[^`\n]*+`?|\S++)",
    re.I,
)  # a quote (\" escapes inside) to its closing quote, an unclosed one to the end of the line, else one token
_TO_EOL = re.compile(r"(?i)cookie")
# A count right before a bare `pass:` with words after it is a test result ("23 pass: upload then answer",
# node --test and other runners), not a password label (ORCH-447). Tight, because the same scan guards relay
# sends and publish (security review ORCH-493): only `:`, only the bare word, the count in ASCII digits and
# only at the start of a line or right after `(`, `,` or `;`; a space after the colon and at least two words
# on the label's own line. `pass: 12`, `db pass: x`, `user 42 pass: x y`, `5432 pass: x`, `3 pass:x y`,
# a value on the next line and `23 pass=x` stay secret. Reads at most 32 characters before the name (linear).
_COUNT_ALONE = re.compile(r"[ \t]*+[0-9]++[ \t]++")  # fullmatch: the count is all the line holds before
_COUNT_AFTER = re.compile(r"[(,;][ \t]*+[0-9]++[ \t]++\Z")  # (23 pass: ... / a, 5 pass: ... / x; 2 pass: ...
_COLON_SPACE = re.compile(r":[ \t]++\Z")  # the head's separator part: a space after the colon, no line break
_TWO_WORDS = re.compile(r"[^\s]++[ \t]++[^\s]")  # possessive: a skipped head never rescans its line
# A count and a word of letters right AFTER `pass: ` is a test log summary too ("PASS: 20 of 20 checks
# passed", #2047); `pass: 4711 hunter2`, `pass: 12` and `pass: correct horse battery` stay secret.
_COUNT_THEN_WORDS = re.compile(r"[0-9]++[ \t]++[A-Za-z]{2,}+[ \t]++[^\s]")


def _test_count(text: str, head) -> bool:
    """Is this `pass:` head a test count (see _COUNT_ALONE, _COUNT_AFTER, _COUNT_THEN_WORDS)?"""
    if head.group("sep") != ":" or head.group(1).casefold() != "pass":
        return False
    if "\n" in head.group(2) or _COLON_SPACE.search(head.group(2)) is None:
        return False
    if _COUNT_THEN_WORDS.match(text, head.end()) is not None:
        return True
    start = max(0, head.start() - 32)
    before = text[start : head.start()]
    nl = before.rfind("\n")
    at_line_start = nl != -1 or start == 0  # the whole rest of the line is inside the window
    before = before[nl + 1 :]
    if not ((at_line_start and _COUNT_ALONE.fullmatch(before)) or _COUNT_AFTER.search(before)):
        return False
    return _TWO_WORDS.match(text, head.end()) is not None


# A `name: value` on one line that is code or prose, not a label (#963, #1874). The scan goes on right after
# the separator, so a pair inside the value is still read.
# - a code or text file name with a line number or words after it (token.py:3, test_secret.py: 325 passed);
#   `token.txt: x` (one word) stays a value;
# - three plain words (letters only) after a name that is no password word (Saved keys: run orch ...,
#   R5 (secrets: never in logs), refuse_if_secret_in: refuses ...): keys and tokens are no plain words, only a
#   passphrase is, and that follows a password word (password: correct horse battery, my password: ...,
#   secret: ..., t_pw1234: ...). `token: Ab12x then words` and `api_key: /home/x then words` stay values.
_CODE_FILE = re.compile(
    r"(?i).\.(?:py|pyi|js|mjs|cjs|ts|tsx|jsx|md|txt|log|json|jsonl|ya?ml|toml|sh|go|rs|rb|java|kt|swift|c|h"
    r"|cc|cpp|cs|php|html|css|sql|xml|csv)\Z"
)
_LINE_REF = re.compile(r"[0-9]++(?::[0-9]++)?+(?![^\s,;)])")
_PROSE = re.compile(r"(?:[A-Za-z][a-z]*+[,.;:!?)]?+[ \t]++){2}[A-Za-z][a-z]*+(?![\w/=+-])")
_AUTH_SCHEME = re.compile(r"(?i)(?:bearer|basic|token|digest)(?![a-z])")
_PASSWORD_WORD = re.compile(r"(?:pass(?:word|wd|phrase|code)?|pwd|pswd|pw|pin(?:code)?|secret)\Z")


def _last_word(name: str) -> str:
    words = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", unicodedata.normalize("NFKC", name)).lower()
    return re.split(r"[^a-z0-9]+", words.strip(" _-."))[-1].rstrip("0123456789")


# A test failure or traceback line (ORCH-5875): Python's missing-key error and the name that was missing
# (`KeyError: 'revision'`, also ForeignKeyError and `pkg.KeyError`). The class name splits into "key error",
# which names no secret. Narrow: only the names in _KEY_ERRORS (after no module that names a secret), `:`,
# one quoted name (at most 40 characters: up to four pieces of letters joined by _ . -, no digits), then
# nothing but closing marks and at most six lower-case words to the end of the line. A short letters-only word
# there passes: it reads as the missing name.
_KEY_ERRORS = frozenset({"KeyError", "ForeignKeyError", "MissingKeyError"})  # exact class names only
_MISSING_NAME = re.compile(
    r"(?P<q>[\"'])(?=[^\"'\n]{1,40}+(?P=q))"
    r"_{0,2}+[A-Za-z]{1,20}+(?:[_.-][A-Za-z]{1,20}+){0,3}+_{0,2}+(?P=q)"
    r"[`)\]}.,]*+(?:[ \t]++[a-z]{1,20}+[`)\]}.,]*+){0,6}+[ \t\r]*+(?=\n|\Z)"
)


def _missing_key_line(name: str, text: str, pos: int) -> bool:
    """Is this head a KeyError and the missing name (see _KEY_ERRORS)?"""
    module, _, cls = name.rpartition(".")
    if cls not in _KEY_ERRORS or (module and secret_name(module)):
        return False
    return _MISSING_NAME.match(text, pos) is not None


def _code_or_prose(text: str, head) -> bool:
    """Is this `name: value` head code or prose rather than a label (see _CODE_FILE, _PROSE)?"""
    if head.group("sep") != ":" or "\n" in head.group(2):
        return False
    pos, name = head.end(), head.group(1)
    if _missing_key_line(name, text, pos):
        return True
    if _CODE_FILE.search(name) and (_LINE_REF.match(text, pos) or _TWO_WORDS.match(text, pos)):
        return True
    if _PROSE.match(text, pos) is None or _AUTH_SCHEME.match(text, pos) is not None:
        return False
    return _PASSWORD_WORD.search(_last_word(name)) is None


# A value that is exactly the placeholder (also in matching quotes) is already hidden, not a secret: the ONE
# place that says so. The url-encoded one safe_url writes (?token=%5Bhidden%5D&a=1) ends at its `&`. Anything
# else glued to it or after it is a value like any other and goes through the detector unchanged.
# `[key <name>]` (a key kept for a ticket, ORCH-3003/3022) is the same kind of mark: the name of a stored key,
# never its value (a profile name: lower-case letters, digits and dashes, at most 32).
_PLACEHOLDER = re.compile(
    r"(?P<q>[\"'`]?)\[hidden\](?P=q)\Z|%5[Bb]hidden%5[Dd](?=&|\Z)"
    r"|(?P<k>[\"'`]?)\[key [a-z][a-z0-9-]{0,31}+\](?P=k)(?:\Z|(?=[ \t\r\n]))"
)


# A value that names WHERE a key file is, not the key, is no secret (ORCH-1026: release_deploy_key =
# ~/.ssh/deploy_rsa was refused). The whole value (optionally in matching quotes) must be a path under a home
# folder (~/ $HOME/ ${HOME}/ /Users/ /home/ /root/, path characters only); the label must hold no password,
# token or secret word; and the label must END in file, path or dir (key_file, ssh_key_path) or the value go
# into a .ssh folder (deploy_key = ~/.ssh/x). Everything else path-shaped stays a secret (api_key=/home/AbCd,
# password=~/.ssh/x, file_password=~/x): base64 and passwords can look like paths (outside review).
# Anything around the path keeps the value a value.
_HOME = r"(?:~|\$HOME|\$\{HOME\}|/Users|/home|/root)"
_PATH_PART = r"[\w.@+-]++"
_HOME_PATH = re.compile(rf"(?P<q>[\"']?){_HOME}(?:/{_PATH_PART})++/?(?P=q)[ \t\r]*+\Z")
_NOT_KEY_FILE = frozenset(
    {"pass", "password", "passwd", "passphrase", "pwd", "secret", "token", "pin", "otp", "totp", "cookie"}
    | {"session", "sid", "sig", "credential", "credentials", "auth"}
)
_FILE_WORDS = frozenset(
    {"file", "files", "path", "paths", "dir", "keyfile", "keypath", "certfile", "pemfile"}
)


# ORCH-5183: the same path as Windows writes it (`C:\Users\Jörg Müller\.ssh\id_ed25519`; a folder may hold
# a blank, the file at its end may not), and after the bare label `key` a path to a file whose ending says it
# holds a key (`key: /home/x/keys/a.pem`). Never with a random-looking piece in the path.
_WIN_HOME_PATH = re.compile(
    r"(?P<q>[\"']?)[A-Za-z]:\\{1,2}Users\\{1,2}"
    rf"(?:{_PATH_PART}(?: {_PATH_PART})*+\\{{1,2}})++{_PATH_PART}(?P=q)"
    r"[ \t\r]*+\Z"
)
_KEY_FILE_END = re.compile(r"(?i)\.(?:pem|ppk|p8|p12|pfx|key|pub|crt|cer)[\"']?[ \t\r]*+\Z")
_SSH_FOLDER = re.compile(r"[\\/]\.ssh[\\/]")


def _names_key_file(name: str, text: str, pos: int, end: int) -> bool:
    """Is the value text[pos:end] of label `name` only where a key file is (see _HOME_PATH)?"""
    value = text[pos:end]
    home = _HOME_PATH.match(text, pos, end) is not None
    if not home and _WIN_HOME_PATH.match(text, pos, end) is None:
        return False
    plain = not any(secretscan._looks_secret(p) for p in re.split(r"[\\/\"']", value))
    if not home and not plain:
        return False
    words = re.split(r"[_.-]+", re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name).lower())  # keyFile: key, file
    if not _NOT_KEY_FILE.isdisjoint(words):
        return False
    if words[-1] in _FILE_WORDS or _SSH_FOLDER.search(value) is not None:
        return True
    return words == ["key"] and plain and _KEY_FILE_END.search(value) is not None


# A value that cannot be a secret, whatever the label's rules above say (ORCH-2710, ORCH-2806). Each is the
# whole value: anything glued to it keeps it a value, and the scan goes on right after it.
# - a printf conversion (`n_tokens=%d`, `tokens: %d (max %d)`, `token='%s'`, `%5.2f`, `%lld`, `%zu`): the
#   place a program writes a value to, as its log strings sit in a compiled program (whisper.cpp). After any
#   label; `%s3cret`, `%2F%2Fx` and `%61` are no conversion. After `:` (the value is the rest of the line)
#   only more conversions, plain words and small numbers may follow (`token: %d hunter2xyz9` stays a value),
#   after a password word only more conversions. After `=` (the value ends at the next blank) the conversion
#   is the whole value: only what closes a format string may stand between it and the blank (_PRINTF_END:
#   `n_ctx=%d\n");`, `key=%s, `, `api_key=%s&page=%d`). A password that starts like a conversion and goes on
#   after punctuation (`password=%s-<more>`, `token=%s;<more>`) stays a value (ORCH-3084).
# - ticket ids (`sessions: ORCH-2700, ORCH-2701`, `session=DM1-12`): capitals, a dash, a number, as orch
#   writes them. After `:` the list is all the line holds. Not after a password or one-time-code word
#   (`password: ADMIN-2024`, `otp: AB-123456`).
# - helper session names after the plural `sessions` (`sessions: t_c62wui, ORCH-12`, ORCH-6514): orch names
#   a helper session by its ticket's own id, `t_` and exactly six lower-case letters or digits. A walk's step
#   list goes on with one fixed phrase (`; live (Working) one used: none`, or such names after `used:`). No
#   free words: `; password: <word>` must stay refused. After `session`, `token` or a password word such a
#   text keeps the rules of a value.
# - one letter in a line of arithmetic (`n_seq_tokens = T / B;`, `key = k;`): a key or token is never one
#   letter. Only when everything after it on the line is operators and operands of at most three characters,
#   and not after a password word (`pw: x`, `pin = a` stay).
_PRINTF = re.compile(
    r"(?P<q>(?:\\*+[\"'`])?+)%(?:[0-9]++\$)?+[-+ #0']*+(?:[0-9]++|\*)?+(?:\.(?:[0-9]++|\*))?+"
    r"(?:hh|h|ll|l|L|z|j|t|q)?+[diouxXeEfFgGaAcspn@](?P=q)(?![\w%])"
)
_PRINTF_BARE = _PRINTF.pattern.replace("(?P<q>", "(?:").replace("(?P=q)", "[\"'`]?+")
_PRINTF_REST = re.compile(
    rf"(?:[ \t(\[,;]*+(?:{_PRINTF_BARE}|(?:[A-Za-z]{{1,20}}+|[0-9]{{1,5}}+)(?!\w))[)\],.;:!?]*+)*+\s*+"
)
_PRINTF_END = re.compile(
    rf"(?:[&;,][A-Za-z_][\w.-]{{0,40}}+={_PRINTF_BARE}|\\++[nrtv0\"'`]|[)\]}}\"'`,;.:!?]){{0,8}}+"
    r"(?=\s|\Z)"
)
_PRINTF_ONLY = re.compile(rf"(?:[ \t(\[,;]*+{_PRINTF_BARE}[)\],.;:!?]*+)*+\s*+")
_TICKET_ID = r"[A-Z][A-Z0-9]{1,3}+-[1-9][0-9]{0,5}+(?![\w-])"
_TICKET_IDS = re.compile(rf"{_TICKET_ID}(?:(?:[ \t]*+,[ \t]*+|[ \t]++(?:and[ \t]++)?+){_TICKET_ID})*+[.;]?+")
_SESSION_ID = r"t_[a-z0-9]{6}(?![\w-])"
_SESSION_NAME = rf"(?:{_SESSION_ID}|{_TICKET_ID})"
_SESSION_LIST = rf"{_SESSION_NAME}(?:(?:[ \t]*+,[ \t]*+|[ \t]++(?:and[ \t]++)?+){_SESSION_NAME})*+"
_SESSION_NAMES = re.compile(
    rf"{_SESSION_LIST}(?:; live \(Working\) one used: (?:none(?![\w-])|{_SESSION_LIST}))?+[.;]?+"
)
_ONE_LETTER = re.compile(
    r"[A-Za-z](?=(?:[ \t]*+[-+*/%<>|&^()=;,][ \t]*+\w{0,3}+)*+[ \t\r]*+(?:\n|\Z))(?![\w])"
)
_CODE_WORDS = frozenset({"otp", "totp", "code", "passcode", "pincode"})
# a count after a plural name (`sessions=87%`, `"sessions": 12,`, `| tokens: 4096 |`, ORCH-3556): a plural
# names how many, and a session id, key or token is never a number of at most six digits. The name is the
# plural alone or with a count word before it (max_tokens, n_sessions); not secrets or credentials (a
# password can be digits) and not a kind of key (wifi_keys). The number ends at a blank, the end of the line
# or what closes a table cell, a list or a JSON field, with at most a closing quote or backtick and a full
# stop before it; after a `,` `;` `|` `)` `]` `}` only a blank, a quote, another closer or the line end may
# follow (`12,Zk9f...` stays a value). The scan goes on after it. `session=12`, `pin: 1234`,
# `sessions=12ab`, `sessions=1234567` stay values.
_COUNT_NAMES = frozenset({"sessions", "keys", "tokens", "cookies", "sigs"})
_COUNT_CLOSE = frozenset(",;|)]}\"'`")
_COUNT_WORDS = frozenset({"max", "min", "n", "num", "total", "active", "open", "used", "count"})
_COUNT = re.compile(
    r"(?P<q>[\"']?+)[0-9]{1,6}+(?:\.[0-9]{1,4}+)?+%?+(?P=q)"
    r"(?=[`\"']?+\.?+(?:\s|\Z|[,;|)\]}](?:[\s`\"',;|)\]}]|\Z)))"
)


def _count_name(name: str) -> bool:
    """Is a label a plural that names how many (sessions, max_tokens, n-sessions), see _COUNT_NAMES?"""
    words = re.split(r"[_.\-\s]+", re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name.strip("\"'`")).lower())
    words = [w for w in words if w]
    return bool(words) and words[-1] in _COUNT_NAMES and set(words[:-1]) <= _COUNT_WORDS


# ORCH-6622: orch's own run id (runs.py: `r_` and 8 random letters) and the number of one of its calls
# (`r_pw4xq26r:1`, the helper spend log): the random letters may spell "pw" or "key". Only this shape:
# the whole id, `:` with no blank, at most three digits, then only what closes
# a field, as after a count (_COUNT_CLOSE).
_RUN_ID = re.compile(r"r_[a-z0-9]{8}")
_CALL_NUMBER = re.compile(r"[0-9]{1,3}+(?=[`\"']?+\.?+(?:\s|\Z|[,;|)\]}](?:[\s`\"',;|)\]}]|\Z)))")
_BLANK = re.compile(r"[ \t\r]*+")
_SHAPE_REST = 400


# `data-key` names an element of a page (`<div data-key="after-answer">`, `[data-key=device-link]`,
# `'data-key':'card-go-' + q.id`): a diff of a page or a script is full of them (ORCH-5094). The value is no
# secret when it is such a name: small plain words, at most two short numbers (`q1`, `x0`, `60`) after them,
# a variable put in (`${id}`, `' + id + '`), joined with `+` only to more of these or to a variable. It may
# start with a variable of short letters-only words after the quoted attribute (`'data-key':key + '-open'`).
# Only this attribute: any other name (data-token, data-api-key) and any other value (random letters,
# `hunter2`, capitals) keeps its rules.
_DOM_SEP = r"[-_.:]"
_DOM_ID = r"[A-Za-z_$][A-Za-z_$.?]{0,30}+"  # a variable inside a name: no digits
_DOM_WORD = (
    rf"(?:[a-z]{{1,20}}+(?![A-Za-z0-9])|\$\{{{_DOM_ID}\}}"
    rf"|'[ \t]*+\+[ \t]*+{_DOM_ID}[ \t]*+\+[ \t]*+'|\"[ \t]*+\+[ \t]*+{_DOM_ID}[ \t]*+\+[ \t]*+\")"
)
_DOM_NUMBER = r"[a-z]{0,2}+[0-9]{1,3}+(?![A-Za-z0-9])"
_DOM_NAME = re.compile(
    rf"{_DOM_WORD}(?:{_DOM_SEP}{_DOM_WORD}){{0,12}}+"
    rf"(?:{_DOM_SEP}{_DOM_NUMBER}(?:{_DOM_SEP}{_DOM_WORD}){{0,4}}+){{0,2}}+{_DOM_SEP}?+"
)
_DOM_QUOTE = re.compile(r"\\*+[\"'`]")
_DOM_PLUS = re.compile(r"[ \t]*+\+[ \t]*+")
_DOM_OPEN = re.compile(r"\([ \t]*+!?+")
_DOM_PICK = re.compile(r"[ \t]*+(\|\||\?\?|\?)[ \t]*+")
_DOM_ELSE = re.compile(r"[ \t]*+:[ \t]*+")
_DOM_CLOSE = re.compile(r"[ \t]*+\)")
_DOM_VAR = re.compile(r"[A-Za-z_$][\w$]{0,40}+(?:\??\.[A-Za-z_$][\w$]{0,40}+){0,5}+")
_DOM_FIRST = re.compile(r"[a-z][A-Za-z]{0,11}+(?:\??\.[a-z][A-Za-z]{0,11}+){0,3}+(?=[ \t]*+[+},])")
_DOM_GLUE = re.compile(rf"{_DOM_SEP}++")  # the `'-'` between two variables
_DOM_LETTERS = re.compile(r"[A-Za-z]++")
_DOM_CAMEL = re.compile(r"[A-Z]?[a-z]++|[A-Z]++")
_DOM_NEXT = re.compile(r"[\s,;)\]}>\"'`]{0,20}+([A-Za-z0-9+/=_~-]*+)")


def _dom_random(value: str) -> bool:
    """Does a run of letters read like random ones: over 15 letters without a capital between, six consonants
    in a row, or capitals all over (`aXbYcZdWeQ`)? A word of a name or a variable does not."""
    for run in _DOM_LETTERS.findall(value):
        parts = _DOM_CAMEL.findall(run)
        if len(parts) > 5 or max(map(len, parts)) > 15 or secretscan._CONSONANTS.search(run):
            return True
    return False


def _dom_name(text: str, head) -> int | None:
    """Where the value of a `data-key` ends when it is the name of an element (see _DOM_NAME), else None. Only
    as a page or a script writes it: `data-key=` with no blank, or the quoted `'data-key':`. A line of
    settings (`data-key: x`, `data-key = "x"`) keeps the full rule."""
    if head.group(1) != "data-key":
        return None
    script = head.group("sep") == ":" and head.group(2).lstrip("\\")[:1] in ("'", '"')
    if not script and head.group(2) != "=":
        return None
    end = _dom_end(text, head, _DOM_FIRST.match(text, head.end()) if script else None)
    return None if end is None or _dom_random(text[head.end() : end]) else end


def _dom_item(text: str, pos: int, *, quoted: bool = True) -> int | None:
    """Where one item in the brackets ends: a quoted name (`'start-'`) or a variable; else None."""
    if quoted and (q := _DOM_QUOTE.match(text, pos)) is not None:
        m = _DOM_NAME.match(text, q.end())
        return m.end() + len(q.group(0)) if m is not None and text.startswith(q.group(0), m.end()) else None
    m = _DOM_VAR.match(text, pos)
    return None if m is None or secretscan._looks_secret(m.group(0)) else m.end()


def _dom_group(text: str, pos: int) -> int | None:
    """Where a bracketed part of a name ends that only picks one of two, `(w.id || w.name)` or
    `(on ? 'start-' : 'ask-')`, else None (ORCH-6314)."""
    if (m := _DOM_OPEN.match(text, pos)) is None:
        return None
    if (end := _dom_item(text, m.end(), quoted=False)) is None or (op := _DOM_PICK.match(text, end)) is None:
        return None
    if (end := _dom_item(text, op.end())) is None:
        return None
    if op.group(1) == "?":
        if (colon := _DOM_ELSE.match(text, end)) is None or (end := _dom_item(text, colon.end())) is None:
            return None
    close = _DOM_CLOSE.match(text, end)
    return None if close is None else close.end()


def _dom_end(text: str, head, first) -> int | None:
    """Where the value ends by its form alone; `first` is the variable it starts with, if any."""
    pos = head.end()
    if first is None and _DOM_QUOTE.match(text, pos) is None:
        # [data-key=device-link]: without quotes only in a selector
        m = _DOM_NAME.match(text, pos) if head.start() and text[head.start() - 1] == "[" else None
        return m.end() if m is not None and text[m.end() : m.end() + 1] == "]" else None
    for part in range(8):
        if (q := _DOM_QUOTE.match(text, pos)) is not None:
            glue = _DOM_GLUE.match(text, q.end()) if part else None  # `+ '-open'`, or only the `'-'`
            m = _DOM_NAME.match(text, glue.end() if glue is not None else q.end()) or glue
            if m is None or not text.startswith(q.group(0), m.end()):
                return None
            pos = m.end() + len(q.group(0))
        elif part and (group := _dom_group(text, pos)) is not None:
            pos = group
        else:
            m = _DOM_VAR.match(text, pos) if part else first
            if m is None or secretscan._looks_secret(m.group(0)):
                return None
            pos = m.end()
        if (plus := _DOM_PLUS.match(text, pos)) is None:
            break
        pos = plus.end()
    else:
        return None
    after = text[pos : pos + 1]
    if head.group("sep") != ":":
        return pos if not after or after.isspace() or after in ",;)]}>/" else None
    # after `:` the value is the rest of the line: only a closed field ends it
    if after and after not in ",;)]}\r\n":
        return None
    return None if secretscan._looks_secret(_DOM_NEXT.match(text, pos).group(1)) else pos


# ORCH-5183: an ssh setting has "key" or "authentication" in its name and one of a few fixed words as its
# value (`-o StrictHostKeyChecking=accept-new`); a keyboard shortcut after the bare label `key`
# (`key: Ctrl+Shift+P`) is modifier keys and one more key. Neither can hold a secret: the whole
# value is one of these words.
_SSH_SETTING = re.compile(
    r"(?i)(?:-o)?(?:StrictHostKeyChecking|UpdateHostKeys|VerifyHostKeyDNS|AddKeysToAgent"
    r"|(?:Password|Pubkey|Hostbased|KbdInteractive|ChallengeResponse|GSSAPI)Authentication)"
)
_SSH_VALUE = re.compile(r"(?i)(?:yes|no|ask|off|confirm|accept-new)(?=[\"'`]?+[.,;)]*+(?:\s|\Z))")
_SHORTCUT = re.compile(
    r"(?i)[\"'`]?+(?:(?:Ctrl|Control|Cmd|Command|Alt|Option|Shift|Meta|Super|Win)[ \t]*+\+[ \t]*+){1,4}+"
    r"(?:F[0-9]{1,2}|Enter|Return|Tab|Space|Esc|Escape|Delete|Backspace|Up|Down|Left|Right|[^\W_])"
    r"(?=[\"'`]?+[.,;)]*+(?:\s|\Z))"
)
_AFTER_FIXED = re.compile(r"[\"'`.,;) \t\r]*+")


def _fixed_words(text: str, head) -> int | None:
    """Where the value ends when it is an ssh setting's word or a keyboard shortcut, else None. After `:` the
    value is the rest of the line: nothing else may stand there."""
    name, pos = head.group(1), head.end()
    if _SSH_SETTING.fullmatch(name) is not None:
        m = _SSH_VALUE.match(text, pos)
    else:
        m = _SHORTCUT.match(text, pos) if name.casefold() == "key" else None
    if m is None:
        return None
    if head.group("sep") == ":" and _AFTER_FIXED.fullmatch(text, m.end(), _line_end(text, pos)) is None:
        return None
    return m.end()


def _no_secret_shape(text: str, head) -> int | None:
    """Where the scan goes on when the value at head.end() is a printf conversion, a list of ticket ids, one
    letter of arithmetic (see _PRINTF) or the name of a page's element (_dom_name), else None. Reads at most
    _SHAPE_REST characters of the line (linear over a line of many labels); a rule that needs the whole rest
    of a longer line does not apply."""
    if (named := _dom_name(text, head)) is not None:
        return named
    if (fixed := _fixed_words(text, head)) is not None:
        return fixed
    pos = head.end()
    nl = text.find("\n", pos, pos + _SHAPE_REST + 1)
    end = nl if nl != -1 else min(len(text), pos + _SHAPE_REST)
    whole = nl != -1 or end == len(text)  # the line ends inside the window
    if (
        _RUN_ID.fullmatch(head.group(1))
        and text[pos - 1] == ":"
        and (m := _CALL_NUMBER.match(text, pos, end))
    ):
        rest = text[m.end() : end].lstrip(" \t\r")
        if (whole or rest) and (not rest or rest[0] in _COUNT_CLOSE):
            return m.end()
    colon = head.group("sep") == ":"  # the value is the rest of the line
    last = _last_word(head.group(1))
    password = _PASSWORD_WORD.search(last) is not None
    if (m := _PRINTF.match(text, pos, end)) is not None:
        rest = _PRINTF_ONLY if password else _PRINTF_REST
        if colon:
            if whole and rest.fullmatch(text, m.end(), end) is not None:
                return m.end()
        elif _PRINTF_END.match(text, m.end()) is not None:  # no end limit: the window's edge is no blank
            return m.end()
    if password:
        return None
    if last.casefold() == "sessions" and (m := _SESSION_NAMES.match(text, pos, end)) is not None:
        if whole and _BLANK.fullmatch(text, m.end(), end) is not None:
            return m.end()
        if not colon and m.end() < end and text[m.end()].isspace():
            return m.end()
    if (m := _TICKET_IDS.match(text, pos, end)) is not None and last not in _CODE_WORDS:
        if whole and _BLANK.fullmatch(text, m.end(), end) is not None:
            return m.end()
        if not colon and m.end() < end and text[m.end()].isspace():
            return m.end()
    if whole and (m := _ONE_LETTER.match(text, pos, end)) is not None:
        return m.end()
    if _count_name(head.group(1)) and (m := _COUNT.match(text, pos, end)) is not None:
        # after `:` the value is the rest of the line: past the count only what closes a field, a cell or a
        # list may come next (`tokens: 4096 <value>` stays a value; `"sessions": 12, "ok": 1` is a count)
        rest = text[m.end() : end].lstrip(" \t\r")
        if not colon or not rest or rest[0] in _COUNT_CLOSE:
            return m.end()
    return None


class _Hit:
    """What callers use of a regex match: group(0..3), start(), end() (1 name, 2 separator, 3 value)."""

    def __init__(self, text, head, end):
        self._g = (text[head.start() : end], head.group(1), head.group(2), text[head.end() : end])
        self._span = (head.start(), end)

    def group(self, i=0):
        return self._g[i]

    def start(self):
        return self._span[0]

    def end(self):
        return self._span[1]


# ORCH-5865 (issue 6574): `sorted(rows, key=lambda r: ...)` is Python's sort argument, no secret. Only the
# name `key` with `=`, a lambda head with a parameter and a space after its colon (so the body is never the
# matched value), and a short body that uses the parameter, holds no quoted text but field lookups and empty
# strings, and has nothing random-looking.
_SORT_KEY = re.compile(r"lambda\s++([A-Za-z_]\w*+)(?:\s*+,\s*+[A-Za-z_]\w*+)*+\s*+:(?=\s)")
_LOOKUP = re.compile(r"""(?:\[|\.get\()\s*+(["'])[A-Za-z_]{1,40}+\1|(?<![\w"'])(?:""|'')(?![\w"'])""")
_SORT_BODY_MAX = 200  # a longer rest of the line is judged as before; also keeps the scan linear


def _sort_key_lambda(text: str, pos: int) -> bool:
    """Does a sort key's lambda start at text[pos:]?"""
    if (m := _SORT_KEY.match(text, pos)) is None:
        return False
    body = text[m.end() : m.end() + _SORT_BODY_MAX + 1].split("\n", 1)[0]
    if len(body) > _SORT_BODY_MAX or re.search(rf"\b{m.group(1)}\b", body) is None:
        return False
    rest = _LOOKUP.sub("", body)
    return '"' not in rest and "'" not in rest and not secretscan._random_piece(body)


class _KV:
    """The `name: value` scan (finditer/search/sub like a compiled regex). finditer and search look at the raw
    AND the NFKC form (a fullwidth name is caught); sub works on the text as given (redact normalizes)."""

    @staticmethod
    def _hits(text):
        pos = 0
        while (head := _KV_HEAD.search(text, pos)) is not None:
            pos = head.end()
            if not secret_name(head.group(1)):
                continue
            if head.group(1) == "key" and head.group("sep") == "=" and _sort_key_lambda(text, pos):
                continue
            cookie = _TO_EOL.search(head.group(1)) is not None
            if _test_count(text, head) or (not cookie and _code_or_prose(text, head)):
                continue
            if "\n" not in head.group(2):
                skip = _no_secret_shape(text, head)
                if skip is not None:
                    pos = skip
                    continue
            if head.group("sep") == ":" or cookie:
                end = _line_end(text, pos)  # the rest of the line, scanned once: the scan goes on after it
                if _PLACEHOLDER.fullmatch(text, pos, end):  # the value IS the placeholder: nothing to hide
                    pos = end
                    continue
            else:
                if head.group(1).startswith("-") and head.group("sep") == "=":
                    ph = _flag_placeholder(text, pos, _line_end(text, pos))
                    if ph is not None:  # --token=<token>: the flag rule's placeholder (ORCH-2762)
                        pos = ph
                        continue
                val = _KV_VAL.match(text, pos)
                end = val.end() if val is not None else pos
                # the placeholder may hold a space ([key shop-hook]): matched up to the line end too
                ph = _PLACEHOLDER.match(text, pos, end) or _PLACEHOLDER.match(text, pos, _line_end(text, pos))
                if ph is not None:
                    pos = ph.end()  # only the placeholder is the value; the scan goes on right after it
                    continue
            if not cookie and _names_key_file(
                head.group(1), text, pos, end
            ):  # where a key file is: no secret
                pos = end
                continue
            if end > pos:
                yield _Hit(text, head, end)
                pos = end

    @classmethod
    def finditer(cls, text):
        norm = unicodedata.normalize("NFKC", text)
        yield from cls._hits(text)
        if norm != text:
            yield from cls._hits(norm)

    @classmethod
    def search(cls, text):
        return next(cls.finditer(text), None)

    @classmethod
    def sub(cls, repl, text):
        out, last = [], 0
        for hit in cls._hits(text):
            out.append(text[last : hit.start()])
            out.append(repl(hit))
            last = hit.end()
        out.append(text[last:])
        return "".join(out)


_SECRET_KV = _KV()

# Command-line flags. A long flag whose name secret_name() accepts (the one predicate, no second word list)
# hides the value after it: --password x, --password=x, --token x, --api-key "a b" (an en or em dash for --
# too: word processors make one of it). A short flag only after one of _FLAG_COMMANDS, anywhere on its line
# (after a prompt, sudo, a path, `&&`, `|`, `docker compose exec db`; .exe too), and only that command's
# password flag, case-sensitive (mysql -P is the port), alone or last in a cluster: mysql -pX / -p X,
# sshpass -p x, redis-cli -a x, curl -u user:pass, curl -su user:pass. -p 8080, ls -a, psql -p 5432 and
# --port 8080 stay. The value stays on the flag's line, and a command's flags end where the next command on
# the line starts. A secret long flag followed by another long flag has no value (--password --token x: x
# is hidden). Argv lists and quoted arguments count too (subprocess.run(["mysql", "-phunter2"]),
# command: ["redis-server", "--requirepass", "x"], "args": ["--token", "x"], sh -c 'mysql "-px"'): a flag
# may start right after a quote, `[`, `,` or `(`, its value may be the next quoted list item, and a value
# inside the flag's own quotes ends at the closing quote. Linear: one lookbehind-guarded start per flag
# and per path run, possessive runs, each line end is found once, and every scan goes on after the last
# one (nothing is scanned twice).
_FLAG_COMMANDS = {
    "mysqldump": "p",
    "mysql": "p",
    "mariadb-dump": "p",
    "mariadb": "p",
    "mysqladmin": "p",
    "mysqlimport": "p",
    "mysqlcheck": "p",
    "sshpass": "p",
    "redis-cli": "a",
    "curl": "u",
}
_LIST_SEP = r"[\"'`]\s*+,\s*+"  # "--token", "x": the end of one quoted list item and the start of the next
_LONG_FLAG = re.compile(rf"(?<![\w.-])(?:--|[\u2013\u2014])([\w.-]++)(?:=|[ \t]++|(?P<item>{_LIST_SEP}))")
# The boolean (argument-less) short flags per command, which may stand before the password letter in one
# cluster (curl -su x, mysql -sNpX). A cluster whose earlier letter is not one of them is not a cluster: the
# text after that letter is its value (mysql -upX: the user is pX), not a password.
_BOOL_SHORT = {
    "mysql": "ABCEGHINTUVWbfinqrstvw",
    "mysqldump": "acdefklnqQRtvx",
    "mariadb": "ABCEGHINTUVWbfinqrstvw",
    "mariadb-dump": "acdefklnqQRtvx",
    "mysqladmin": "EfrsvV",
    "mysqlimport": "dfiLlrsv",
    "mysqlcheck": "1aABcCeFfgmoqrsv",
    "sshpass": "ev",
    "redis-cli": "cex234",
    "curl": "sSLkvifIOJgGNZaR#",
}
_SHORT_FLAGS = {  # the letter alone (-pX: X is the value) or after boolean letters only (-su x)
    cmd: re.compile(rf"(?<![^\s\"'`\[,(])-[{re.escape(bools)}]*+{letter}(?:(?P<item>{_LIST_SEP})|[ \t]*+)")
    for cmd, letter in _FLAG_COMMANDS.items()
    for bools in (_BOOL_SHORT[cmd],)
}
# the next list item after "--token", : a quoted string, an already hidden value, else up to the item's end
_ITEM_VAL = re.compile(r"\"(?:[^\"\\\n]|\\.)*+\"?|'[^'\n]*+'?|`[^`\n]*+`?|\[hidden\]|[^\s,\])]++")
# ORCH-5888: in program code an unquoted list item after the quoted flag is a name (`"--token", rel.token`),
# never a written value. Only a whole plain or dotted name of letters and `_` the list goes on after: a word
# with a digit stays a value (a commented-out line may hold one).
_NAME_ITEM = re.compile(r"[A-Za-z_]++(?:\.[A-Za-z_]++)*+(?=\s*+[,)\]])")
# A shell argument can concatenate quoted and bare pieces. Hide the whole argument, including curly
# quotes copied from prose, rather than leaving the piece after a closing quote visible (ORCH-2952).
_FLAG_VAL = re.compile(
    r"""(?:"(?:[^"\\\n]|\\.)*+"?|'(?:[^'\\\n]|\\.)*+'?|`[^`\n]*+`?|“[^”\n]*+”?|‘[^’\n]*+’?|[^\s"'`“”‘’]++)++"""
)
# the rest of a value inside the flag's own quotes ("-phunter2", "--token abc"): up to the closing quote
_IN_QUOTES = {
    '"': re.compile(r'(?:[^"\\\n]|\\.)++'),
    "'": re.compile(r"[^'\n]++"),
    "`": re.compile(r"[^`\n]++"),
}
_SHELL_OP = re.compile(r"(?:&&?|\|\|?|;|>>?|<)(?!\S)")
_CMD = re.compile(
    r"(?i)(?<![\w.~/\\-])(?:[\w.~/\\-]*[/\\])?("
    + "|".join(re.escape(c) for c in _FLAG_COMMANDS)
    + r")(?:\.exe)?(?![\w.-])"
)  # any case: MYSQL.EXE on Windows; the flag letters stay case-sensitive (mysql -P is the port)


def _line_end(text: str, pos: int) -> int:
    end = text.find("\n", pos)
    return len(text) if end == -1 else end


def _flag_value(text: str, flag, end: int):
    """The value match after a flag match, or None: the next quoted list item ("--token", "x"), the rest
    inside the flag's own quotes ("-px", "--token x"), else one token or one quoted string."""
    pos = flag.end()
    quote = text[flag.start() - 1] if flag.start() else ""
    if flag.group("item") is not None:
        return _ITEM_VAL.match(text, pos, end)
    if quote in _IN_QUOTES:
        # A closing quote can be followed by another piece of the same shell argument.
        inside = _IN_QUOTES[quote].pattern
        tail = rf"(?:{re.escape(quote)}(?=[^\s),;\]}}])(?=[^\n]*[A-Za-z0-9]){_FLAG_VAL.pattern})?"
        return re.compile(inside + tail).match(text, pos, end)
    return _FLAG_VAL.match(text, pos, end)


_NEXT_FLAG = ("--", '"--', "'--", "`--")
# ORCH-2762: a long flag's value that only names one is no value: an angle placeholder (`--token <token>`,
# `--token "<your token>"`, the docs' own commands) or a plain variable reference (`$ORCH_TOKEN`,
# `${ORCH_TOKEN}`, `%ORCH_TOKEN%`; `$name` in lower case may be a value). A word with a digit in brackets
# (`<s3cr3t99>`) stays a value, as in the name: value rule (secretscan._names_a_value); a `${X:-default}` is
# not taken here (its default may be one). The placeholder must be the WHOLE value: with an opening quote it
# is closed by the same quote right after it (`"<token> x"` and `"<token>,x"` are values, so is an unclosed
# `"<token>`); only prose punctuation or closing brackets may follow, and then the argument must end. A quote
# after it counts only when it closes one that is open before the flag (run("x --token <t>"), not <t>" y").
_FLAG_TAIL = r"(?P<tail>[.:!?,;)\]\"'`]*+)(?=\s|\Z)"
_FLAG_ANGLE = re.compile(r"(?P<q>[\"'`]?)(<[A-Za-z][\w .:()/,+-]{0,80}+>)(?P=q)" + _FLAG_TAIL)
_FLAG_REF = re.compile(
    r"(?P<q>[\"'`]?)(\$\{[A-Za-z_]\w*+\}|\$[A-Z_][A-Z0-9_]*+|%[A-Za-z_]\w*+%)(?P=q)" + _FLAG_TAIL
)


# ORCH-6396: "session" is also an ordinary word. A flag that is secret only because of it (--session,
# --resume-session, --no-session-persistence; not --session-token) followed by a blank and a plain lower-case
# word is prose ("the --session flag"). A session value with digits, capitals, marks, over 15 letters or
# five consonants in a row still counts.
_SESSION_WORD = re.compile(r"(?i)(?<![a-z])sessions?(?![a-z])")
_PLAIN_NEXT = re.compile(r"(?![a-z]*[b-df-hj-np-tv-xz]{5})[a-z]{1,15}+(?=[.,:;!?)\]]*+(?:\s|\Z))")


def _prose_after_session(text: str, flag, end: int) -> bool:
    return (
        flag.group(0)[-1] in " \t"
        and not secret_name(_SESSION_WORD.sub("", flag.group(1)))
        and _PLAIN_NEXT.match(text, flag.end(), end) is not None
    )


def _closes_open_quote(text: str, pos: int, tail: str) -> bool:
    """Does every quote in `tail` close a quote of the same kind that is still open before pos on its line?"""
    start = text.rfind("\n", 0, pos) + 1

    def count(c):
        return sum(
            text[i] == c
            and not (c == "'" and i > start and text[i - 1].isalnum() and text[i + 1 : i + 2].isalnum())
            for i in range(start, pos)
        )

    return all(count(c) % 2 == 1 for c in set(tail) & set("\"'`"))


def _flag_placeholder(text: str, pos: int, end: int) -> int | None:
    """The end of a placeholder or reference that is a long flag's whole value at pos, else None."""
    if (m := _FLAG_REF.match(text, pos, end)) is None:
        m = _FLAG_ANGLE.match(text, pos, end)
        if m is not None and not secretscan._names_a_value(m.group(2)):
            m = None
    if m is not None and _closes_open_quote(text, pos, m.group("tail")):
        return m.end()
    return None


def _flag_values(text: str, code: bool = False) -> list[tuple[int, int]]:
    """(start, end) of every secret flag value in text, unsorted; values may overlap. code=True: the text is
    program code, so a name as the next list item is no value (_NAME_ITEM)."""
    spans = []
    pos, eol = 0, -1
    while (flag := _LONG_FLAG.search(text, pos)) is not None:
        pos = flag.end()
        if pos > eol:
            eol = _line_end(text, pos)
        if not secret_name(flag.group(1)) or (text.startswith(_NEXT_FLAG, pos) and flag.group(0)[-1] != "="):
            continue  # a plain flag, or a secret one with no value: --password --token x, "--password", "--x"
        if _prose_after_session(text, flag, eol):
            continue
        if code and flag.group("item") is not None and _NAME_ITEM.match(text, pos, eol):
            continue
        if (ph := _flag_placeholder(text, pos, eol)) is not None:
            pos = ph  # --token <token>, --token=$ORCH_TOKEN: names the value, nothing to hide
            continue
        if (val := _flag_value(text, flag, eol)) is not None:
            spans.append(val.span())
            pos = val.end()
    cmds, eol = list(_CMD.finditer(text)), -1
    for i, cmd in enumerate(cmds):
        flag_rx, pos = _SHORT_FLAGS[cmd.group(1).lower()], cmd.end()
        if pos > eol:
            eol = _line_end(text, pos)
        end = min(eol, cmds[i + 1].start()) if i + 1 < len(cmds) else eol  # up to the next command
        while (flag := flag_rx.search(text, pos, end)) is not None:
            pos = flag.end()
            if _SHELL_OP.match(text, pos, end):
                continue  # mysql -p && next: no value (mysql asks for it)
            if (val := _flag_value(text, flag, end)) is not None:
                spans.append(val.span())
                pos = val.end()
    return spans


def _hide_flag_values(t: str, code: bool = False) -> str:
    """Each secret flag value becomes [hidden] (overlapping values become one); the flag itself stays."""
    out, last = [], 0
    for start, end in sorted(_flag_values(t, code)):
        if start >= last:
            out += [t[last:start], HIDDEN]
        last = max(last, end)
    out.append(t[last:])
    return "".join(out)


# query parameter names: the secret-name words and a few old substrings anywhere, the label words (and a
# bare pass) as whole words; secret_name() too (camelCase)
_SECRET_PARAM = re.compile(
    "(?i)" + _words_rx("[_-]?") + r"|key|sig|code|password|passwd"
    r"|(?<![a-z])(?:" + "|".join(SECRET_LABEL_WORDS) + r")(?![a-z])"
)
HIDDEN = "[hidden]"
_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z")


_IMAGE_KINDS = {  # magic bytes -> the file extensions that type may carry
    b"\x89PNG\r\n\x1a\n": (".png",),
    b"\xff\xd8\xff": (".jpg", ".jpeg"),
    b"GIF87a": (".gif",),
    b"GIF89a": (".gif",),
}


_PACKED_MAGIC = (b"%PDF", b"PK\x03\x04", b"\xd0\xcf\x11\xe0")


def _is_image(data: bytes, name: str) -> bool:
    """A real image of the type its extension names (png, jpeg, gif, webp); its bytes are still scanned."""
    ext = Path(name).suffix.lower()
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ext == ".webp"
    return any(data.startswith(magic) and ext in exts for magic, exts in _IMAGE_KINDS.items())


PNG_MAX_CHUNKS = 10000  # a bounded walk: more chunks than this = can not be checked
# the critical chunks and the ancillary ones a picture's metadata uses (owner 11 Dec, ORCH-3998: metadata is
# kept, never dropped). Text, Exif, XMP and colour profiles are read by the scan (compressed ones unpacked,
# _png_meta); any other chunk (unknown, an animation's frames) could carry what the scan can not read
PNG_CHUNKS = {b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"pHYs"}
PNG_META_CHUNKS = {
    b"tEXt", b"zTXt", b"iTXt", b"eXIf", b"iCCP", b"tIME", b"bKGD", b"sBIT", b"hIST", b"sPLT", b"cICP",
    b"mDCv", b"cLLi", b"iDOT", b"oFFs", b"pCAL", b"sCAL",
}  # fmt: skip
PNG_META_MAX = 4 * 1024 * 1024  # all unpacked metadata of one PNG together; more = can not be checked


def _png_inflate(body: bytes, budget: list[int]) -> bytes | None:
    """A zlib stream of a PNG text chunk or colour profile, unpacked within the budget; None when broken,
    not one whole stream, or over the budget."""
    d = zlib.decompressobj()
    try:
        out = d.decompress(body, budget[0] + 1)
    except zlib.error:
        return None
    if len(out) > budget[0] or not d.eof or d.unused_data.strip(b"\x00"):
        return None
    budget[0] -= len(out)
    return out


def _png_meta_body(kind: bytes, body: bytes, budget: list[int]) -> bytes | None:
    """The readable form of one metadata chunk: compressed text and profiles unpacked, others as they are."""
    if kind == b"zTXt" or kind == b"iCCP":
        k = body.find(b"\x00")
        if k < 0 or k + 2 > len(body) or body[k + 1] != 0:
            return None
        text = _png_inflate(body[k + 2 :], budget)
        return None if text is None else body[:k] + b"\x00" + text
    if kind == b"iTXt":
        k = body.find(b"\x00")
        if k < 0 or k + 3 > len(body):
            return None
        flag, method = body[k + 1], body[k + 2]
        lang = body.find(b"\x00", k + 3)
        key = body.find(b"\x00", lang + 1) if lang >= 0 else -1
        if key < 0 or flag not in (0, 1) or (flag and method != 0):
            return None
        if not flag:
            return body
        text = _png_inflate(body[key + 1 :], budget)
        return None if text is None else body[: key + 1] + text
    return body


def _png_meta(data: bytes) -> list[bytes] | None:
    """The metadata of a PNG the scan can read whole, else None. Its chunks are walked (bounded): the critical
    ones and the metadata ones (PNG_META_CHUNKS) pass, nothing may follow IEND. Returns the readable form of
    every metadata chunk (compressed text, XMP and colour profiles unpacked, at most PNG_META_MAX together),
    so the scan reads them next to the raw bytes. Every other image type, and anything odd, is None."""
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return None
    pos, meta, budget = 8, [], [PNG_META_MAX]
    for _ in range(PNG_MAX_CHUNKS):
        if pos + 8 > len(data):
            return None  # no IEND
        length = int.from_bytes(data[pos : pos + 4], "big")
        kind = data[pos + 4 : pos + 8]
        end = pos + 12 + length  # length, type, data, crc
        if end > len(data):
            return None
        if kind in PNG_META_CHUNKS:
            body = _png_meta_body(kind, data[pos + 8 : end - 4], budget)
            if body is None:
                return None
            meta.append(body)
        elif kind not in PNG_CHUNKS:  # unknown or animation chunks: unreadable
            return None
        if kind == b"IEND":
            return meta if end == len(data) else None
        pos = end
    return None


def _image_clean(data: bytes) -> bool:
    """True when an image has nowhere to hide text the scan can not read. Only a PNG can be: its chunks are
    walked and its metadata read (_png_meta). Every other image type, and anything odd, is False (fail
    closed)."""
    return _png_meta(data) is not None


def _meta_readings(meta: list[bytes]) -> list[bytes]:
    """Every metadata body as it is and as UTF-16 text (both byte orders and alignments), as UTF-8 bytes."""
    out = []
    for body in meta:
        out.append(body)
        if b"\x00" in body:
            out += [body[k:].decode(c, "ignore").encode() for c in ("utf-16-le", "utf-16-be") for k in (0, 1)]
    return out


def _image_has_secret(data: bytes) -> bool:
    """The raw bytes of a picture, and its metadata as the scan reads it (a PNG's text, XMP, Exif and colour
    profile unpacked, a plain JPEG's segments also as UTF-16), through the one file scan (_has_secret)."""
    meta = _png_meta(data) or _jpeg_walk(data) or []
    return _has_secret(data) or any(_has_secret(t) for t in _meta_readings(meta))


def _clean_full(t: str) -> str:
    """clean_untrusted without its length cut (a whole file, a whole name); plain printable ASCII without a
    comment is already clean (NFC changes nothing, nothing is dropped)."""
    if t.isascii() and t.isprintable() and "<!--" not in t:
        return t
    return clean_untrusted(t, len(t) * 3 + 16)  # NFC grows a text by at most three times


_PICTURE_STARTS = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a", b"RIFF")


def _has_secret(data: bytes, name: str | None = None) -> bool:
    """The file scan is the SAME function as `orch secret scan` (secretscan.find, line by line with the
    detection of redact: patterns, key=value, spaced values, flag values and URL userinfo), so a file the
    CLI passes reaches the phone (#2543); in its raw, NFKC and cleaned (invisible characters and comments
    gone) form. A PNG whose compressed pixel runs are proven (secretscan.passes) gets every rule on its
    label_view and the token patterns on every byte. A secret name counts only with a value of a value's
    shape, and `name` says how the file is read (program code, a page, a style sheet, a test), as at every
    other file door (secretscan.scan_file, ORCH-4718)."""
    scans = secretscan.passes(data)
    # a picture's own bytes with no proof: a label counts only in a run of plain text (#997). Never its
    # unpacked metadata (_meta_readings): that is text, and every line of it is read.
    picture = data.startswith(_PICTURE_STARTS) or data[4:8] == b"ftyp"
    coded = picture and len(scans) == 1 and not secretscan._is_utf8_text(data)
    return any(_scrubbed(blob, labels, name, coded) for blob, labels in scans)


def _scrubbed(data: bytes, labels: bool, name: str | None = None, coded: bool = False) -> bool:
    text = data.decode(errors="ignore")
    cleaned = _clean_full(text)
    forms = (text, cleaned, unicodedata.normalize("NFKC", text), unicodedata.normalize("NFKC", cleaned))
    if coded and labels:  # the runs of each form: a label split by coded bytes or in full width counts too
        if _scrubbed(data, False):
            return True
        forms = tuple(secretscan._text_lines(t, True) for t in (data.decode("latin-1"), *forms))
    how = {
        "code": secretscan.is_code(name),
        "markup": secretscan.is_markup(name),
        "style": secretscan.is_style(name),
        "test": secretscan.is_test(name),
    }
    return any(secretscan.find(t, labels=labels, shape=True, **how) for t in dict.fromkeys(forms))


def _holds_stored_value(root: Path, data: bytes, texts: list[str]) -> bool:
    """True when the file holds a stored key value of the keystore (the value hider: exact needles in all the
    forms it knows). Read as _scan read it (`texts`: the BOM-decoded text of a UTF-16/32 file, else the UTF-8
    text), as raw bytes, with CR removed, NUL-stripped (UTF-16/32 text in a picture's text chunk), as lenient
    UTF-16/32 readings, and cleaned and NFKC-normalized (invisible characters, fullwidth forms). A hider that
    can not be built or fails: True (fail closed)."""
    try:
        h = phone_results.value_hider(root)
        if h is None:
            return True
        more = [data[k:].decode(c, "ignore") for c in ("utf-16-le", "utf-16-be") for k in (0, 1)]
        more += [data[k:].decode(c, "ignore") for c in ("utf-32-le", "utf-32-be") for k in range(4)]
        more.append(data.replace(b"\x00", b"").decode("utf-8", "ignore"))
        seen = list(dict.fromkeys(texts + more))
        seen += [t.replace("\r", "") for t in seen if "\r" in t]
        seen += [unicodedata.normalize("NFKC", _clean_full(t)) for t in list(seen)]
        return h.hide_bytes(data) != data or any(h.hide_text(t) != t for t in dict.fromkeys(seen))
    except Exception:  # noqa: BLE001 - never a failed view, never a pass
        return True


def _scan(data: bytes, name: str) -> str:
    """The verdict of _scan_texts."""
    return _scan_texts(data, name)[0]


def _scan_texts(data: bytes, name: str) -> tuple[str, list[str]]:
    """(verdict, texts). The verdict is one of ok, secret (looks like a password or key) or unknown (can not
    be checked: a PDF, zip, docx, xlsx or any other packed or binary file, or text with NULs; such a file is
    not sent, fail closed). Text (UTF-8, or UTF-32/UTF-16 with a BOM) is scanned as text; an image whose type
    matches its extension is scanned as its raw bytes (text in metadata or after the image is still caught).
    `texts` are exactly the texts the verdict was read from (the BOM-decoded text of a UTF-16/32 file, else
    the lenient UTF-8 text), so every other check of the same file (the stored-value needle check) reads
    it the same way."""
    if any(magic in data for magic in _PACKED_MAGIC):  # pdf, zip/OOXML, OLE office anywhere in the file
        return "unknown", []
    for bom, codec in (
        ((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff"), "utf-32"),  # before UTF-16: same first two bytes
        ((b"\xff\xfe", b"\xfe\xff"), "utf-16"),
    ):
        if data.startswith(bom):
            try:
                text = data.decode(codec)
            except UnicodeDecodeError:
                return "unknown", []
            if "\x00" in text:
                return "unknown", []
            return ("secret" if _has_secret(text.encode(), name) else "ok"), [text]
    if _is_image(data, name):
        meta = _png_meta(data)
        if meta is None:  # unknown chunks or data after the end: can not be checked
            return "unknown", []
        extra = _meta_readings(meta)  # its metadata is read, never dropped (ORCH-3998)
        found = _has_secret(data) or any(_has_secret(t) for t in extra)
        texts = [data.decode(errors="ignore")] + [t.decode(errors="ignore") for t in extra]
        return ("secret" if found else "ok"), texts
    else:
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            return "unknown", []
        if b"\x00" in data:
            return "unknown", []
    return ("secret" if _has_secret(data, name) else "ok"), [data.decode(errors="ignore")]


_ROUNDS = 3
TEXT_CUT = 20000  # redact looks at this much of a text
CUT_MARGIN = (
    128  # ... and drops this much more where it cuts: no token prefix too short for its pattern stays
)


def _round(t: str) -> str:
    """One round: clean, scrub the cleaned raw form, NFKC, scrub again; out = scrub(NFKC(scrub(clean(raw)))).
    When the raw and the NFKC form of the cleaned text do not agree on whether there is a secret, the whole
    value is hidden (fail closed); with no secret in either the cleaned text is returned unchanged. A text
    longer than TEXT_CUT is scrubbed as cut (TEXT_CUT + 1 characters: a token inside is matched whole), then
    its last CUT_MARGIN characters go and it ends in [hidden]: a token cut in two at the limit could leave a
    prefix that no pattern knows any more."""
    c = clean_untrusted(t, TEXT_CUT + 1)
    out = _scrub_round(c)
    if len(c) > TEXT_CUT and out != HIDDEN:
        out = out[: max(0, len(out) - CUT_MARGIN)] + HIDDEN
    return out


def _scrub_round(c: str) -> str:
    n = unicodedata.normalize("NFKC", c)
    raw_hit, norm_hit = _scrub_text(c) != c, _scrub_text(n) != n
    if raw_hit != norm_hit:
        return HIDDEN
    if not raw_hit:
        return c  # nothing secret in either form: shown as it is (not NFKC: … stays …)
    return _scrub_text(unicodedata.normalize("NFKC", _scrub_text(c)))


def redact(text: str) -> str:
    """Plain, safe text for the phone: invisible/control characters and comments go (clean_untrusted), then
    anything that looks like a key, token or password is replaced by [hidden]. One pipeline iterated to a
    fixed point: scrub(NFKC(scrub(clean(raw)))) repeats until the text stops changing, because
    cleaning or normalizing can join text into a new secret (a hidden comment between two halves, fullwidth
    names). Not stable after _ROUNDS rounds: the whole value is hidden."""
    t = str(text)
    for _ in range(_ROUNDS):
        nxt = _round(t)
        if nxt == t:
            return t
        t = nxt
    return HIDDEN


# A label with a value but no separator, in fixed shapes only (never prose): SQL `PASSWORD 'x'` (quoted),
# `IDENTIFIED BY x` / `IDENTIFIED BY PASSWORD 'x'`, .netrc `login u password x`, and a line that is only
# `password x`. The value is hidden, the label stays. Linear: a lookbehind-guarded start per word or line,
# possessive runs, the scan goes on after each value.
_SPACED_VALUES = (
    re.compile(
        r"(?i)(?<![\w.-])(?:(?:password|passwd)[ \t]++(?=['\"])"
        r"|identified[ \t]++by(?:[ \t]++password)?[ \t]++"
        r"|login[ \t]++\S++[ \t]++(?:password|passwd)[ \t]++)(?P<v>'[^'\n]*+'?|\"[^\"\n]*+\"?|\S++)"
    ),
    re.compile(r"(?im)^[ \t]*+(?:password|passwd)[ \t]++(?P<v>\S++)(?=[ \t]*+$)"),
)


# ACCEPTED GAPS: the one list of known cases that redact, the file scan (_has_secret, _scan) and the value
# hider (phone_results) do NOT catch; tests/test_phone_results.py pins what is covered.
# - a secret split across lines (a flag value after a `\` continuation, a key wrapped over two lines; a
#   value on the line after a label-only line IS caught by secretscan.find, #1532),
#   or base64, hex, URL-encoded or otherwise encoded so no pattern or label is visible (the value hider
#   knows these forms of a STORED value, not of others);
# - homoglyph or confusable names (Cyrillic `раssword=x`, a modifier-letter colon `password꞉x`): NFKC does
#   not map them;
# - short flags of commands not in _FLAG_COMMANDS (psql, docker, ...), long flags without a secret name
#   (curl --user u:p), single-dash long flags (-password x), and a secret value that starts with `--`
#   (--password --hunter2: read as a second flag);
# - a secret in prose without a label or a known shape ("the new one is hunter2"), unless it is a stored
#   value (the value hider);
# - tokens in URL paths other than Slack, Discord and Telegram webhooks (a token as a path segment);
# - a stored value in fullwidth/NFKC form, split over table cells, in base32, or as a host whose case
#   differs (value hider);
# - text drawn in pixels (a terminal screenshot) and bytes inside compressed image data (IDAT): only the raw
#   bytes of an image are scanned; JPEG, GIF and WebP get no structural walk (_image_clean): they are
#   "unknown" and not sent, never checked as clean, except a structurally plain JPEG proof photo or card
#   picture (_photo_verdict: its bytes and metadata are scanned, the compressed picture data is not);
# - a PNG goes with its metadata (ORCH-3998): text, XMP, Exif and colour profile chunks are read (compressed
#   ones unpacked, at most PNG_META_MAX); a PNG with an unknown chunk is not sent (an animated PNG neither);
#   a JPEG with the start bytes of an archive anywhere in it is never a photo (_photo_verdict);
# - a PNG's proven Huffman-coded pixel bytes (pngpixels) skip the label rules (key=value, spaced and flag
#   values; they match there by chance, #1022): a Huffman table chosen on purpose so the coded bytes spell a
#   label and value gets through (an encoding, like base64); token patterns and stored values still apply;
# - HTML and SVG artifacts are active content: entities (`&#112;assword=`) or script (atob) can build any
#   text when the file is shown; the scan sees the source only;
# - past TEXT_CUT redact shows nothing (the text ends in [hidden]); a file is scanned whole;
# - attachments() clips its titles, labels and names without the value hider (a stored value across the
#   cut leaves a prefix the final view check does not know), and _scan/_has_secret do not use it: owned by
#   the upload-gate PR #541, not #497;
# - a label that is not right before its separator (`The password is: x`, `DB password (staging): x`), XML
#   and HTML element or attribute values (`<password>x</password>`, `key="DbPassword" value="x"`), and
#   default-ignorable characters that are not Cf (CGJ U+034F, variation selectors, Hangul fillers) inside a
#   name;
# - URL userinfo with a raw `/`, `?`, `#` in the password or an `@` in the user (`redis://:pa#ss@h`,
#   `https://bob@corp.ch:pw@h`) and scheme-less DSNs (`user:pw@tcp(h)/db`);
# - other operators and languages: `password == "x"`, `||=`, `??=`, `->`, `<-`, Dockerfile `ENV PASSWORD x`,
#   fish `set -x API_TOKEN x`, non-English labels (Kennwort, mot de passe), PuTTY `Private-Lines:`.
# - three plain words after a label that is no password word (`api_key: one two three`), and a code or text
#   file name with a line number or words after it (`token.py: two words`): read as prose (#963, #1874);
# - a value that is only a printf conversion (`token=%s`), a list of ticket ids after a label that is no
#   password word (`sessions: ORCH-12, ORCH-13`) or one letter in a line of arithmetic (`key = k;`): never a
#   secret, nor a count of at most six digits after a plural name (`sessions=87%`, `"max_tokens": 4096`)
#   (_no_secret_shape, ORCH-2710, ORCH-2806, ORCH-3556);
# - in the value-shape scan (secretscan._judge) plain words after `PASS:` in capitals (a test result) and
#   after a `pass:` that does not start its line (`One pass: clean up by path`) are read as prose, also when
#   the first word is a letters-only password (ORCH-2559 closed only the label at the start of a line);
# - in a file that is not UTF-8 text and no PNG (a JPEG, a program, a database), a label and value shorter
#   than secretscan.TEXT_RUN between control characters (`\x01pw=1234\x01`); token patterns and stored
#   values still read every byte (#997).
# Over-redaction is accepted (fail safe): `--token-count 512`, `use --token to set it` hide the next word,
# `bypass=1`, `compass: north` and the rest of a `token: ...` line are hidden.
def _scrub_text(t: str, kv: bool = True, code: bool = False) -> str:
    """kv=False leaves `name: value` pairs to the caller (secretscan's file scan of code, ORCH-2499).
    code=True: the text is program code (_flag_values)."""
    for rx in _SECRET_PATTERNS:
        t = rx.sub(HIDDEN, t)
    if kv:
        t = _SECRET_KV.sub(lambda m: m.group(1) + m.group(2) + HIDDEN, t)
    for rx in _SPACED_VALUES:
        t = rx.sub(lambda m: m.group(0)[: m.start("v") - m.start()] + HIDDEN, t)
    return _hide_flag_values(t, code)


def _clip(text: str, n: int, h=None) -> str:
    """Phone text, at most n characters. With a value hider `h` (every text of a view) each stored key value
    is hidden too: before the scrub and again after it (cleaning can join a value split by an invisible
    character), and before the cut (a cut never leaves part of one)."""
    t = redact(text) if h is None else h.hide_text(redact(h.hide_text(str(text))))
    t = t.strip()
    return t if len(t) <= n else t[: n - 1].rstrip() + "…"


def _secret_param(name: str) -> bool:
    """Does a query parameter name a secret? ?pwd=, ?pass=, ?otp=, ?api_key=, ?authToken=, fullwidth too."""
    return bool(_SECRET_PARAM.search(unicodedata.normalize("NFKC", name))) or secret_name(name)


def safe_url(url: str) -> str | None:
    """http(s) URLs only, without user:password, secret-looking query values hidden, a query key that is
    itself a secret (?eyJ..., ?sk_live_...) hidden with its value. None otherwise (also for a bad port)."""
    u = str(url).strip()
    try:
        p = urllib.parse.urlsplit(u)
        port = p.port  # raises for :99999 or :x
    except ValueError:
        return None
    if p.scheme not in ("http", "https") or not p.hostname or any(c.isspace() for c in u):
        return None
    host = (f"[{p.hostname}]" if ":" in p.hostname else p.hostname) + (f":{port}" if port else "")  # IPv6
    q = urllib.parse.parse_qsl(p.query, keep_blank_values=True)
    pairs = [
        (HIDDEN, HIDDEN) if redact(k) != k else (k, HIDDEN if _secret_param(k) else redact(v)) for k, v in q
    ]
    out = urllib.parse.urlunsplit((p.scheme, host, redact(p.path), urllib.parse.urlencode(pairs), ""))
    return out if len(out) <= 2000 else None


def _url(url, h) -> str | None:
    """safe_url for a view: None too when the address holds a stored key value (a link with a hole in it
    opens nothing useful, so it is left out)."""
    out = safe_url(url)
    return out if out is not None and h.hide_text(out) == out else None


_PASS_OK = re.compile(
    r"(?<![a-z])pass\s*/\s*fail(?![a-z])|(?<![a-z])pass\s+(?:rate|count|total|percent|percentage)(?![a-z])"
)
_NAME_SUBSTR = re.compile(_words_rx(" ?"))
_NAME_WORD = re.compile(
    r"(?<![a-z])(" + "|".join(SECRET_LABEL_WORDS) + r")(?![a-z])"
)  # letters only: key2, pin1
_NAME_PASS = re.compile(r"pass(?![a-z])")  # a word that ends in pass: SSHPASS, DBPASS, smtppass
# a word that ends in pwd or pswd, or pw (ROOTPWD, ADMINPW, pswd; pw only as a word start or at the end of
# a letters-only word, so a random id like r_2wkgpw2e does not count), or in key after a known key kind
# (MASTERKEY, privkey, HMACKEY): a bare key suffix would take Monkey, Hotkey and Turkey too
_NAME_TAIL = re.compile(
    r"(?:pwd|pswd)(?![a-z])|(?<![a-z0-9])pw(?![a-z])|(?<![a-z0-9])[a-z]+pw(?![a-z0-9])|(?:master|encryption|enc|signing|sign|hmac|jwt|license|licence|app|db|crypt"
    r"|priv|aes|rsa|ssh|gpg|pgp)keys?(?![a-z])"
)


def secret_name(name: str) -> bool:
    """Does a label (kv key, column key or label, stat label) name a secret? The name as given AND cleaned
    (invisible characters and comments gone: to<ZWSP>ken, tok<!---->en), each NFKC, then camelCase, _ - .
    split into words, so basic_auth, authCode, X-Api-Key, DB_PASS, SSHPASS, PHPSESSID, session_id, ROOTPWD
    and MASTERKEY match; Author, Keyboard, Monkey, Hotkey, Turkey, Passed and Passage do not. The one
    predicate for labelled values in results, for key=value names in text and for long flags."""
    raw = str(name)
    for form in dict.fromkeys((raw, _clean_full(raw))):
        t = unicodedata.normalize("NFKC", form)
        words = re.sub(r"[_\-.]+", " ", re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", t)).lower()
        words = _PASS_OK.sub(" ", words)  # test-result phrases: Pass/Fail, pass rate, pass count (not passed)
        if words.split()[-1:] == ["store"]:
            continue  # where secrets are kept, not one: password_store, --password-store=basic (#2261)
        if any(rx.search(words) for rx in (_NAME_SUBSTR, _NAME_WORD, _NAME_PASS, _NAME_TAIL)):
            return True
    return False


def size_of(view: dict) -> int:
    return len(json.dumps(view, separators=(",", ":"), ensure_ascii=False).encode())


is_agent_history_author = history.is_agent_history_author  # ONE rule (orch.history)


def _who(by: str, h=None) -> tuple[str, str]:
    """(display name, role) of a history author; `h`, the value hider, hides a stored value before the cut."""
    kind, _, name = str(by).strip().partition(":")
    name = _clip(name or kind, 64, h) or "Someone"
    if unicodedata.normalize("NFKC", kind).casefold() == "agent":
        # A sender suffix or raw phone id is not an agent display name.
        label = unicodedata.normalize("NFKC", name).casefold()
        if not re.fullmatch(r"[a-z0-9._-]{1,64}", label) or label.startswith("ph_"):
            return "orch", "agent"
        return name[:1].upper() + name[1:], "agent"
    return name, "person"


_ADMIN_NOTE = re.compile(
    r"(?:Set|Removed) ext\."
)  # add-on settings notes: admin business, not for a phone chat


def internal_wakeup(entry: dict) -> bool:
    """Hide the legacy automation prompt that used to be logged as helper speech."""
    return entry.get("by") != "you" and str(entry.get("text", "")).startswith(
        "A phone text in the General conversation is waiting for you. Answer it: orch relay send "
    )


def _agent(root: Path, ticket: dict, h=None) -> tuple[str | None, bool]:
    """(agent display name, running now); `h`: the value hider for the name."""
    rec = runs.read(root, ticket["id"])
    running = runs.snapshot(root, rec=rec).held
    name = (rec or {}).get("agent") if running else None
    if not name:
        sessions = sorted(ticket.get("sessions") or [], key=lambda s: str(s.get("last_used", "")))
        name = sessions[-1].get("agent") if sessions else None
    return (_who(f"agent:{name}", h)[0] if name else None), running


def _run_view(root: Path, ticket: dict, h) -> dict | None:
    """The run a phone may stop (ORCH-5928, message-standard.md §5.7 stop_ticket): its id, since when and the
    task it is on. Only for a relay that takes a Stop for this workspace, never for a hidden ticket."""
    from orch import chatstate

    rec = runs.read(root, ticket["id"])
    if (
        not rec
        or runs.snapshot(root, rec=rec).state == "dead"
        or tickets.is_hidden(ticket)
        or not chatstate.takes_stop(root)
    ):
        return None
    rid, since = str(rec.get("run") or ""), str(rec.get("started_at") or "")
    if not re.fullmatch(r"r_[a-z0-9]{6,16}", rid) or not _TIME.fullmatch(since):
        return None
    out = {"id": rid, "since": since}
    doing = next(
        (c for c in ticket.get("checklist") or [] if c.get("state") == "doing" and not c.get("done")), None
    )
    if doing and h is not None and (text := _clip(doing.get("text", ""), 120, h)):
        out["doing"] = text
    return out


def _light_run(root: Path, ticket: dict) -> bool | str:
    """What a light update says of the helper: running or not, and where the phone may stop it also which run
    and which task, so a Stop never names a run that is over (ORCH-5928)."""
    running = _agent(root, ticket)[1]
    now = _run_view(root, ticket, None) if running else None
    if not now:
        return running
    doing = next(
        (c for c in ticket.get("checklist") or [] if c.get("state") == "doing" and not c.get("done")), {}
    )
    return f"{now['id']} {doing.get('id', '')}"


def phone_proof(root: Path, ticket: dict) -> list[dict]:
    """Evidence marked for the phone (role result or check), newest last, from every task. Other evidence
    stays on the computer, also for Load on open (ORCH-3541: listed there by name only, why local)."""
    out = []
    for c in ticket.get("checklist") or []:
        for ev in c.get("evidence") or []:
            if ev.get("role") in PHONE_ROLES:
                out.append(ev)
    return out


def _local_proof(ticket: dict) -> list[tuple[str, str | None]]:
    """(name, at) of each proof file not marked for the phone (support or no role): Load on open lists it
    in `away` (why local) by name only; it is read and uploaded only when the person taps its name
    (ORCH-3541, review ORCH-3625; the tap: ORCH-5924)."""
    out = []
    for c in ticket.get("checklist") or []:
        for ev in c.get("evidence") or []:
            parts = str(ev.get("ref", "")).split("/")
            if (
                ev.get("role") not in PHONE_ROLES
                and ev.get("type") == "file"
                and len(parts) == 5
                and parts[4]
            ):
                out.append((parts[4], ev.get("at")))
    return out


LOAD_MAX = 5  # loads answered per pull (ORCH-3541); the rest wait for the next pull
LOAD_AGE = 120  # seconds: an older load is dropped (the phone stopped waiting long ago)
LOAD_COOLDOWN = 30  # seconds: the same ticket to the same phone again is not rebuilt (ORCH-3689); the
# once-a-minute limit on the phone is not a limit here (a phone can be changed or replaced)
ASKED_KEEP = 20  # files of one ticket the person asked for by a tap that stay on its page (newest first)
ASKED_TICKETS = 200  # tickets with such files
# a bigger PDF, video, sound or office file goes only on a tap: no result waits for its check
EAGER_MAX = 4 * 1024 * 1024
# Kinds the check can not read whole that still go to the person's OWN signed-in phones (ORCH-5924, ORCH-5925:
# the owner accepted it on 25 Dec). Any other unreadable file (a key store, a database, a program) stays here.
_OWN_FILE_EXT = {
    *(".pdf", ".zip", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".key", ".numbers", ".pages"),
    *(".odt", ".ods", ".odp", ".mp4", ".mov", ".m4v", ".webm"),
    *(".mp3", ".m4a", ".aac", ".wav", ".caf", ".aiff"),
}  # fmt: skip
_ZIPPED = {".zip", ".docx", ".xlsx", ".pptx", ".key", ".numbers", ".pages", ".odt", ".ods", ".odp"}
_MP4_BOXES = {b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip"}
_OFFICE_EXT = {
    ".pdf",
    ".zip",
    ".doc",
    ".docx",
    ".xls",
    ".xlsx",
    ".ppt",
    ".pptx",
    ".key",
    ".numbers",
    ".pages",
}


def _away_why(data: bytes, name: str, verdict: str) -> str:
    """Why a file of a full view stays on the computer (ticket_view.away[].why)."""
    if verdict == "mac":
        return "local"  # from This Mac: never through the relay (the phone lists it as on the computer only)
    if verdict == "secret":
        return "secret"
    if Path(name).suffix.lower() in _OFFICE_EXT or any(data.startswith(m) for m in _PACKED_MAGIC):
        return "kind"
    return "unreadable"


def _own_kind(data: bytes, name: str) -> bool:
    """The file is what its extension says, by its first bytes: a key store called cert.pdf or a raw
    server.key is no PDF and no slides, so it stays here like every file nothing can read (ORCH-5925)."""
    ext = Path(name).suffix.lower()
    if not _own_ext(name):
        mp4 = data[4:8] == b"ftyp"
        return ext in IMAGE_EXT and (_is_image(data, name) or (ext in (".heic", ".heif") and mp4))
    if ext == ".pdf":
        return b"%PDF-" in data[:1024]
    if ext in _ZIPPED:
        return data[:4] in (b"PK\x03\x04", b"PK\x05\x06")
    if ext in (".doc", ".xls", ".ppt"):
        return data.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")
    if ext in (".mp4", ".m4v", ".m4a", ".mov"):
        return data[4:8] in _MP4_BOXES
    if ext == ".webm":  # EBML with the webm document type: a Matroska file under this name stays
        return data.startswith(b"\x1a\x45\xdf\xa3") and b"\x42\x82\x84webm" in data[:64]
    if ext in (".mp3", ".aac"):
        return data.startswith(b"ID3") or (data[:1] == b"\xff" and data[1:2] >= b"\xe0")
    head = {".wav": b"RIFF", ".caf": b"caff", ".aiff": b"FORM"}[ext]
    return data.startswith(head)


def _own_ext(name: str) -> bool:
    return Path(name).suffix.lower() in _OWN_FILE_EXT


def _own_checked(data: bytes, name: str) -> bool:
    """With `own`, _scan_verdict ran the check of a file sent directly (relay.scan_blob) on these bytes."""
    return _own_ext(name) and _own_kind(data, name)


def _own_known(root: Path, data: bytes, state: dict | None) -> bool:
    """These very bytes passed the check for the own phones and are on the relay already: a big video is read
    once, not again for every page of its ticket (the check takes about a second per MB). After a change
    of the stored keys it is read again: a value saved later may be in it."""
    from orch import macheld

    got = ((state or {}).get("blobs") or {}).get(blob_scope(root) + hashlib.sha256(data).hexdigest())
    if not (isinstance(got, dict) and got.get("own")) or got["own"] != _keys_mark(root, data):
        return False
    return time.time() - got.get("at", 0) < BLOB_DAYS * 86400 and not macheld.held(root, data)


def _keys_mark(root: Path, data: bytes) -> str | None:
    """A short mark of the stored keys as they are now, different for every file; None: can't be read."""
    from orch import keystore

    try:
        keys = json.dumps(keystore.all_needles(root), sort_keys=True)
    except Exception:  # noqa: BLE001 - then the file is checked in full
        return None
    return hashlib.sha256(hashlib.sha256(data).digest() + keys.encode()).hexdigest()[:16]


def _too_big_unasked(data: bytes, name: str) -> bool:
    return len(data) > EAGER_MAX and _own_ext(name)


def _asked_refs(root: Path, ticket: dict, file: dict) -> list[str]:
    """The files of the ticket the tapped row names (`load_file`), as "evidence/<name>" or "artifacts/<name>":
    found among the ticket's own files by the name its row shows, so a name from outside is never a path. The
    row's time tells two files of one name apart; when none has it (written again since), the name decides."""
    rows = []
    for c in ticket.get("checklist") or []:
        for ev in c.get("evidence") or []:
            parts = str(ev.get("ref", "")).split("/")
            if ev.get("type") == "file" and len(parts) == 5 and parts[3] == "evidence" and parts[4]:
                rows.append((_away_row(parts[4], None, ev.get("at"), "local"), f"evidence/{parts[4]}"))
    for a in tickets.artifacts_list(root, ticket["id"]):
        rows.append((_away_row(a["name"], None, a.get("mtime"), "local"), f"artifacts/{a['name']}"))
    named = [(row, ref) for row, ref in rows if row["name"] == file.get("name")]
    exact = [ref for row, ref in named if file.get("at") and row.get("at") == file["at"]]
    return list(dict.fromkeys(exact or [ref for _, ref in named]))[:2]


def _asked(state: dict | None, tid: str) -> list[str]:
    """The files of this ticket the person fetched by a tap: they stay on its page."""
    kept = (state or {}).get("asked")
    refs = kept.get(tid) if isinstance(kept, dict) else None
    return [x for x in refs if isinstance(x, str) and "/" in x][:ASKED_KEEP] if isinstance(refs, list) else []


def _full_copy(
    root: Path, data: bytes, name: str, photo_ok: bool = False, own: bool = False, state: dict | None = None
) -> tuple[bytes | None, str]:
    """(bytes to send, verdict) for a file of a full view (Load on open): every file goes as it is, with its
    metadata (Exif, XMP, location, PNG text chunks: owner 11 Dec, ORCH-3998), after the scan read it. The
    photo rule is the normal copy's (ORCH-3689): a plain JPEG photo (_photo_verdict) goes only as proof
    (photo_ok), a named artifact the scan can't read stays away as in the normal snapshot. No ticket log
    line: the view lists a refused file in `away` instead."""
    if own and _own_known(root, data, state):
        return data, "ok"
    verdict = _scan_verdict(root, data, name, photo_ok=photo_ok, own=own)
    return (data if verdict == "ok" else None), verdict


def _away_row(name: str, size: int | None, at: str | None, why: str) -> dict:
    row: dict = {"name": _clip(Path(name).name, 255) or "file", "why": why}
    if isinstance(size, int) and size >= 0:
        row["size"] = size
    if _TIME.fullmatch(str(at)):
        row["at"] = at
    return row


def named_artifacts(root: Path, ticket: dict, artifacts: list[dict] | None = None) -> list[str]:
    """Up to 20 artifact names in questions, options, summary or description, in listing order."""
    texts = [ticket.get("summary") or "", ticket.get("description") or ""]
    for question in ticket.get("questions") or []:
        texts.append(question.get("text") or "")
        texts.extend(question.get("options") or [])
    out = []
    if artifacts is None:
        artifacts = tickets.artifacts_list(root, ticket["id"])
    for artifact in artifacts[:200]:
        name = artifact["name"]
        path = Path(name)
        prefix = r"(?:artifacts/)?" if path.suffix and len(path.stem) >= 4 else r"artifacts/"
        pattern = re.compile(r"(?<![\w./-])" + prefix + re.escape(name) + r"(?![\w/-]|\.\w)")
        if any(pattern.search(text) for text in texts):
            out.append(name)
            if len(out) == 20:
                break
    return out


def _proof_file(root: Path, tid: str, ev: dict) -> tuple[str, bytes] | None:
    """(name, bytes) of a copied proof file of this ticket, .orch/tickets/<tid>/evidence/<name>, never
    anything else: the ref has exactly that shape and the read goes through orch.safefile (the one reader)."""
    parts = str(ev.get("ref", "")).split("/")
    if len(parts) != 5 or parts[:4] != [".orch", "tickets", tid, "evidence"]:
        return None
    try:
        data = safefile.read_ticket_file(root, tid, "evidence", parts[4], tickets.MAX_PROOF_BYTES)
    except safefile.TooLarge:
        return None
    return (parts[4], data) if data is not None else None


def result_candidates(root: Path, ticket: dict) -> list[dict]:
    """The block documents the ticket holds today, as phone_results candidates: the agent's proof (a copied
    evidence file `<name>.json` holding an orch.blocks/1 document, role result or check). `from` is set here
    to agent (the core overwrites a producer's own value), `checked` only for a step that is done with proof.
    Job results (j_ ids) and results computed by orch have no store yet: nothing to add for them."""
    from orch import macheld

    tid = ticket["id"]
    at0 = ticket["updated_at"] if _TIME.fullmatch(str(ticket.get("updated_at"))) else tickets.now()
    out: list[dict] = []
    for step in ticket.get("checklist") or []:
        for ev in step.get("evidence") or []:
            if ev.get("role") not in PHONE_ROLES or ev.get("type") != "file":
                continue
            f = _proof_file(root, tid, ev)
            if not f or not f[0].lower().endswith(".json") or len(f[1]) > 256 * 1024:
                continue  # a valid document is at most 64 KB
            if macheld.held(root, f[1]):
                continue  # check original bytes before parsing or rewriting the document
            try:
                doc = json.loads(f[1].decode("utf-8"))
            except Exception:  # ValueError, UnicodeDecodeError, RecursionError: never a failed send
                continue
            if not isinstance(doc, dict) or doc.get("schema") != "orch.blocks/1":
                continue
            doc["from"] = "agent"
            r = {
                "id": artifact_id("file", str(ev.get("ref", ""))),
                "from": "agent",
                "at": ev["at"] if _TIME.fullmatch(str(ev.get("at"))) else at0,
                "doc": doc,
            }
            if title := str(ev.get("title") or doc.get("title") or ""):
                r["title"] = title  # cut only after the hider (phone_results)
            if step.get("done") and step.get("evidence"):
                r["checked"] = True
            out.append(r)
    return out


def _state_path(root: Path) -> Path:
    return net.secrets_dir(root) / "phone-views.json"


def load_state(root: Path) -> dict:
    s = net.read_json(_state_path(root), {})
    if not isinstance(s, dict):
        s = {}
    s.setdefault("tickets", {})
    s.setdefault("blobs", {})
    return s


def save_state(root: Path, s: dict) -> None:
    net.write_json(_state_path(root), s, True)


STATE_LOCK_STALE = 10  # no more than the wait: a lock left by a holder that died is broken before giving up


def _break_stale_lock(lock: Path) -> bool:
    """Take away a lock left by a holder that died (gone, or older than STATE_LOCK_STALE; it is only ever
    held for one file write), the way the core's ticket lock is taken over (tickets.break_stale, ORCH-2369):
    under a marker, judged again there, removed in place. Before (ORCH-2411) it was renamed away and put
    back, and in that gap another writer could make a lock of its own."""
    return tickets.break_stale(lock, after=STATE_LOCK_STALE)


@contextlib.contextmanager
def _state_locked(root: Path, wait: float = 10.0):
    """One read-modify-write of phone-views.json at a time (sync, sync_open, remember, view_for may run in
    several orch processes at once). Its own lock, held only around the file, never around a send: remember()
    runs inside the relay lock (an ack while the inbox is handled), and the relay lock is not reentrant."""
    lock = net.secrets_dir(root) / "phone-views.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    end = time.monotonic() + wait
    from orch import procs

    token = procs.lock_token()  # names its holder: a holder that died frees the lock at once
    looked: dict[str, float] = {}
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            try:
                os.write(fd, token)
            finally:
                os.close(fd)
            break
        except (
            FileExistsError,
            PermissionError,
        ):  # Windows: a lock being deleted refuses with PermissionError
            if tickets.left_behind(lock, STATE_LOCK_STALE, looked) and _break_stale_lock(lock):
                continue
            if time.monotonic() > end:
                raise Refused("The phone view state is busy. Try again in a moment.") from None
            time.sleep(0.02)
    try:
        yield
    finally:
        # only our own lock goes, never one a later holder made (a holder removes the lock it made itself)
        with contextlib.suppress(OSError):
            if tickets.holds_lock(lock, token):
                procs.unlink(lock)


def update_state(root: Path, fn) -> dict:
    """fn(state) changes the freshly read state under the lock; it is then saved. Returns the state."""
    with _state_locked(root):
        st = load_state(root)
        fn(st)
        save_state(root, st)
        return st


# APP0-APP15 (JFIF, Exif/XMP, ICC, IPTC, maker data) and COM: metadata, read as raw bytes and UTF-16
_JPEG_META_OK = {*range(0xE0, 0xF0), 0xFE}
_JPEG_PLAIN = {0xDB, 0xC4, 0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xDD, 0xDA}
JPEG_META_MAX = 128 * 1024  # all metadata segments together
JPEG_PLAIN_MAX = 8 * 1024  # all table/frame segments together (real files use ~1 KB): no payload room


def _jpeg_walk(data: bytes) -> list[bytes] | None:
    """The metadata segments of a JPEG that is structurally plain, else None: only known segments, then the
    entropy data up to one EOI that ends the file (NUL padding allowed). Nothing may follow (no archive behind
    the picture), bounded metadata."""
    if not data.startswith(b"\xff\xd8"):
        return None
    pos, meta, size, plain = 2, [], 0, 0
    while pos + 4 <= len(data):
        if data[pos] != 0xFF:
            return None
        m = data[pos + 1]
        n = int.from_bytes(data[pos + 2 : pos + 4], "big")
        if n < 2 or pos + 2 + n > len(data):
            return None
        if m in _JPEG_META_OK:
            size += n
            meta.append(data[pos + 4 : pos + 2 + n])
            if size > JPEG_META_MAX:
                return None
        elif m not in _JPEG_PLAIN:
            return None
        else:
            plain += n
            if plain > JPEG_PLAIN_MAX:
                return None
        pos += 2 + n
        if m == 0xDA:  # entropy-coded data: FF00 and RSTn are data, any other marker ends it
            while pos + 1 < len(data):
                if data[pos] == 0xFF and data[pos + 1] not in (0x00, *range(0xD0, 0xD8)):
                    break
                pos += 1
            if data[pos : pos + 2] != b"\xff\xd9":
                return None
            return meta if not data[pos + 2 :].strip(b"\x00") else None
    return None


def _photo_verdict(data: bytes) -> str:
    """ok / secret / unknown for an evidence JPEG `_scan` could not fully check: it must be structurally plain
    (_jpeg_walk) and neither its bytes nor the UTF-16 readings of its metadata may hold a secret. Any other
    format is unknown (fail closed)."""
    if any(magic in data for magic in _PACKED_MAGIC):  # an archive in a metadata segment: never unpacked
        return "unknown"
    meta = _jpeg_walk(data)
    if meta is None:
        return "unknown"
    texts = [data]
    for codec in ("utf-16-le", "utf-16-be"):  # both byte orders, both alignments, over the whole file
        texts += [data[k:].decode(codec, "ignore").encode() for k in (0, 1)]
    return "secret" if any(_has_secret(t) for t in texts) else "ok"


def _scan_verdict(root: Path, data: bytes, name: str, photo_ok: bool = False, own: bool = False) -> str:
    """ok / secret / unknown / mac: the verdict of the one secret check (_scan), with no side effect.
    `mac`: the file came from This Mac and stays on the workspace (mac.md §2.1, ORCH-4452).
    `own`: the file goes to the person's own signed-in phones and nowhere else. A picture, PDF, video, sound
    or office file the check can not read whole then passes the check of a file sent directly
    (relay.scan_blob: everything readable in it, also inside a zip) instead of staying here (ORCH-5925)."""
    from orch import macheld

    if macheld.held(root, data):
        return "mac"
    try:
        verdict, texts = _scan_texts(data, name)
    except Exception:  # a malformed file skips only itself, never the whole view
        verdict, texts = "unknown", []
    if verdict == "unknown" and photo_ok and _is_image(data, name):
        verdict = _photo_verdict(data)
    if own and (verdict == "unknown" or (verdict == "ok" and _own_ext(name))) and _own_kind(data, name):
        from orch import relay

        try:
            if phone_results.value_hider(root) is None:
                return "unknown"  # the stored keys can not be read, so nothing can be compared with them
        except Exception:  # noqa: BLE001 - never a pass
            return "unknown"
        try:
            relay.scan_blob(data, root=root, name=name)
        except Refused:
            return "secret"
        if verdict == "unknown":
            return "ok"
    if verdict == "ok" and _holds_stored_value(root, data, texts):
        verdict = "secret"  # the exact value of a stored key, whatever the label (or none)
    return verdict


def _mac_why(root: Path, data: bytes) -> str:
    from orch import macheld

    return (
        f"it came from {macheld.whose(root, data)}, so it stays on the workspace (open it on the dashboard)"
    )


def _skip_why(root: Path, data: bytes, verdict: str) -> str:
    if verdict == "mac":
        return _mac_why(root, data)
    return (
        "it looks like it holds a password or key"
        if verdict == "secret"
        else "it can't be checked for passwords"
    )


def _scan(
    root: Path,
    tid: str,
    data: bytes,
    name: str,
    state: dict | None,
    photo_ok: bool = False,
    own: bool = False,
) -> bool:
    """The one secret check in front of every phone upload (proof files, named artifacts and card pictures):
    True when `data` may be sent. A file that looks like a password or key, or can't be checked, is not sent
    and is marked once in the ticket log and in state["secret_skipped"] (fail closed). `photo_ok` (evidence
    and card pictures): a picture that can't be fully checked (a JPEG photo) still goes when it is
    structurally plain and neither its bytes nor its metadata hold a secret (_photo_verdict)."""
    if own and _too_big_unasked(data, name):
        return False  # the ticket's page on the phone lists it; a tap fetches it
    if own and _own_known(root, data, state):
        return True
    verdict = _scan_verdict(root, data, name, photo_ok, own)
    if verdict == "ok":
        return True
    _note_skipped(root, tid, data, name, verdict, state)
    return False


def _note_skipped(root: Path, tid: str, data: bytes, name: str, verdict: str, state: dict | None) -> None:
    """A file the secret check refused: one line on the ticket and in state["secret_skipped"], once."""
    name = Path(name).name
    why = _skip_why(root, data, verdict)
    if state is not None:
        skipped = state.setdefault("secret_skipped", [])
        key = f"{name}:{hashlib.sha256(data).hexdigest()}"
        if key not in skipped:
            with contextlib.suppress(Exception):
                tickets.log(root, tid, f"{name} was not sent to the phone: {why}.", "orch")
            skipped.append(key)
            del skipped[:-200]


def blob_scope(root: Path) -> str:
    """Whose blobs these are: the relay URL plus this workspace id. Blob ids are valid on one relay only."""
    try:
        cfg = net.load_service(root, "relay")
        return f"{cfg.get('url', '')}|{cfg.get('workspace', '')}|"
    except (Refused, OSError, ValueError, KeyError):
        return "|"


def forget_blobs(root: Path, keep_scope: str | None = None, blob_ids=()) -> None:
    """Drop cached blob ids: every entry outside `keep_scope` (a relay change), and/or the named blob ids (the
    relay says it does not have them)."""
    ids = set(blob_ids)

    def fn(st):
        st["blobs"] = {
            k: v
            for k, v in st["blobs"].items()
            if (keep_scope is None or k.startswith(keep_scope)) and v.get("blob_id") not in ids
        }

    update_state(root, fn)


def blob_ids_in(doc) -> set[str]:
    """Every blob_id named anywhere in a snapshot."""
    out: set[str] = set()
    if isinstance(doc, dict):
        for k, v in doc.items():
            if k == "blob_id" and isinstance(v, str):
                out.add(v)
            else:
                out |= blob_ids_in(v)
    elif isinstance(doc, list):
        for v in doc:
            out |= blob_ids_in(v)
    return out


def _upload(root: Path, data: bytes, state: dict, own: bool = False, strict: bool = False) -> dict | None:
    """Upload a proof file once (cached by relay, workspace, content): {blob_id, size} or None.
    own: the page goes to the own phones only and `data` just passed that check (_scan_verdict), or did
    before (_own_known): remembered with the blob, and not read a second time on the way out.
    strict: the relay's refusal is raised as it came, so the caller can tell "away or busy" from "refused"."""
    from orch import relay

    sha = blob_scope(root) + hashlib.sha256(data).hexdigest()
    got = state["blobs"].get(sha)
    if got and time.time() - got.get("at", 0) < BLOB_DAYS * 86400:
        if own:
            got["own"] = _keys_mark(root, data)
        return got
    try:
        send = relay._call if own else relay._api
        blob = send(root, "POST", "/v1/blobs", data, 300)[1]
    except Refused:
        if strict:
            raise
        return None
    if not isinstance(blob, dict) or blob.get("sha256") != sha[-64:] or blob.get("size") != len(data):
        return None
    got = {"blob_id": blob["blob_id"], "size": len(data), "at": time.time()}
    if own:
        got["own"] = _keys_mark(root, data)
    state["blobs"][sha] = got
    return got


def artifact_id(source: str, ref: str) -> str:
    """a_ + 12 hex of sha256("<source>\\n<ref>"): stable across revisions (vectors/phone-v3-v1.json).
    source = the evidence type (pr, commit, file, url, command, note) or "link" for ticket refs."""
    return "a_" + hashlib.sha256(f"{source}\n{ref}".encode()).hexdigest()[:12]


def _short(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


_PUBLISHED = re.compile(r"^/(?:f|a)/([A-Za-z0-9_.-]+)")


def _url_art(source: str, url: str, kind_hint: str | None = None) -> tuple[str, str]:
    """(kind, rev) of an artifact that is a link: a published page or app is html (rev = its publish id or app
    name), a pull request pr, a commit commit (rev = the commit sha), anything else link."""
    path = urllib.parse.urlsplit(url).path
    if m := _PUBLISHED.match(path):
        return "html", m.group(1)
    if source == "pr" or kind_hint == "pr":
        return "pr", _short(url)
    if source == "commit" or kind_hint == "commit" or re.search(r"/commit/([0-9a-f]{7,40})", path):
        c = re.search(r"/commit/([0-9a-f]{7,40})", path)
        return "commit", c.group(1) if c else _short(url)
    return "link", _short(url)


# ORCH-2540 (issue 3547, owner's choice 30 Nov): a link THIS workspace shared opens on its own paired phone
# with its key. The ticket file and every view keep the link without the key (R5.1, tickets.drop_link_keys);
# only relay.send_text puts the key back, for a send to this workspace's own paired phones (`ph_…` in its
# list, or `person` when the relay fans out: a send to all `phones` is also shown to the admin's subscribers).
# ORCH-3539 (owner pick A1, 9 Dec, `security`): for those phones the link is whole everywhere, also inside
# text (summary, history, chat line), and a link to an app THIS workspace published carries its view token
# (`?token=apv_…`, kept in `.orch/secrets/apps/view-tokens.json` since the deploy; nothing is minted). The
# outgoing scan lets exactly that token through, only inside a link to that app on this workspace's publish
# server, only to its own phones (mask_own_links); any other secret in the same message is still refused. The
# relay keeps it encrypted at rest (its admin could read it: accepted by the owner for his own phones). Other
# workspaces, groups, subscribers, the ticket file, git and logs never get it. ORCH-6867: the same goes for a
# link another workspace shared, whose key the save of a ticket kept here (linkkeys). Off switches: sign out a
# lost phone (no new messages), Stop sharing the file or renew the app's token in Publish (old links die).
_SHARED_FILE = re.compile(r"/f/([A-Za-z0-9_-]{1,64})/?")


def publish_origin(root: Path) -> tuple[str, str] | None:
    """(scheme, host[:port]) of the publish server this workspace shares on, or None when not connected."""
    cfg = net.read_json(net.secrets_dir(root) / "publish.json", None)
    if not isinstance(cfg, dict) or not isinstance(cfg.get("url"), str):
        return None
    try:
        p = urllib.parse.urlsplit(cfg["url"].strip())
    except ValueError:
        return None
    if p.scheme not in ("http", "https") or not p.netloc:
        return None
    return p.scheme, p.netloc.lower()


def saved_json(path: Path) -> dict:
    saved = net.read_json(path, {}) if path.is_file() else {}
    return saved if isinstance(saved, dict) else {}


def _with_key(url: str, origin: tuple[str, str], files: dict) -> str:
    """`url` with its key when it is a file this workspace shared on its publish server, else as is."""
    if not url.isprintable():  # ORCH-3346: urlsplit drops control characters a browser may keep: fail closed
        return url
    try:
        p = urllib.parse.urlsplit(url)
    except ValueError:
        return url
    if (p.scheme, p.netloc.lower()) != origin:
        return url
    if (m := _SHARED_FILE.fullmatch(p.path)) and not p.query:
        key = files.get(m.group(1))
        if isinstance(key, str) and re.fullmatch(r"[A-Za-z0-9_-]{16,128}", key):
            return f"{origin[0]}://{origin[1]}/f/{m.group(1)}#k={key}"
    return url


def with_link_keys(root: Path, view: dict, whole: bool = True) -> dict:
    """A copy of `view` for this workspace's own paired phones (ORCH-2540, ORCH-3539 A1): every link to a
    file this workspace shared carries its key (`#k=`) and every link to an app it published carries its
    view token (`?token=`), in a link's address and inside text. `whole=False` (a fanned-out send to all
    `phones`): only the file keys in the address (`url`) of a link, as before A1. Nothing shared: `view`."""
    if not isinstance(view, dict):
        return view
    if whole:
        out = whole_links(root, view)
    else:
        origin = publish_origin(root)
        files = saved_json(net.secrets_dir(root) / "files" / "keys.json") if origin else {}
        out = _url_keys(view, origin, files) if files else view
    if out is view:
        return view
    full = all(isinstance(out.get(k), list) for k in ("history_tail", "attachments", "checklist"))
    if not full:
        return out
    # the keys make it longer: still under the snapshot budget. A task text cut in the middle of a token
    # loses the rest of it (a part of a token never goes out: the scan would refuse the whole update)
    out = fit(out)
    for c in out["checklist"]:
        if isinstance(c.get("text"), str) and c["text"].endswith("\u2026"):
            c["text"] = _CUT_TOKEN.sub("\u2026", c["text"])
    return out


_CUT_TOKEN = re.compile(r"[?&]token=[A-Za-z0-9_-]*\u2026$|#k=[A-Za-z0-9_-]*\u2026$")


def _url_keys(view, origin, files):
    def walk(obj):
        if isinstance(obj, dict):
            return {
                k: (_with_key(v, origin, files) if k == "url" and isinstance(v, str) else walk(v))
                for k, v in obj.items()
            }
        if isinstance(obj, list):
            return [walk(v) for v in obj]
        return obj

    return walk(view)


# May a key go back onto the link at this place in a text? Never inside another address
# (`https://other/?u=https://pub/…` would hand the key to the other site), so it is decided by what stands
# between the last blank and the link (ORCH-3339, ORCH-3346, one rule since ORCH-6867). Only an ASCII space,
# tab or line break is a blank: Python's \s also counts control characters, NBSP and line separators, on which
# a browser may not split. Allowed: nothing, opening and Markdown marks (`**https://…`, `(https://…`), a word
# with a colon or `=` (`Overview:https://…`) and the address of a Markdown link (`[Q3 report](https://…`, also
# when its text is the link itself). Anything else, also every control or invisible character and a word that
# could be an address (`other.example/…`), leaves the link cut, which is safe.
_BLANKS = " \t\n\r\f\v"
_OPENING = re.compile(r"""[(<\["'*_`|~]*""")
_WORD_COLON = re.compile(r"""[(\["'*_`|~]*(?!https?:)[^\W_][\w'-]*[)\]"'*_`]*[:=][*_`]*""", re.IGNORECASE)
_LABEL_MARKS = frozenset(".,:;!?'\"()[*_`|&+/#%-")
_LOOK_BACK = 50_000  # characters; a link with a longer line before it stays cut (no slow page, R8.3)
_WORD_MAX = 2_000


def _plain_words(s: str) -> bool:
    """Only letters, digits and usual marks, and nothing a phone or browser could read as an address."""
    for c in s:
        if c in _LABEL_MARKS:
            continue
        if unicodedata.category(c)[0] not in "LN" or not unicodedata.normalize("NFKC", c).isalnum():
            return False
    return "//" not in s and not ("." in s and any(c in s for c in "/?#%"))


def _md_label_ok(s: str, at: int, i: int) -> bool:
    """`](` or `](<` stands right before the link at `i`; the word it ends began at `at`."""
    before = s[at:i].removesuffix("<")
    if not before.endswith("]("):
        return False
    end = i - (1 if s[i - 1] == "<" else 0) - 2
    line = max(s.rfind("\n", max(0, at - _WORD_MAX), end), at - _WORD_MAX, 0)
    if "[" not in s[line:end]:
        return False
    word = s[at:end]
    if _plain_words(word):
        return True
    # `[https://pub/f/x#k=…](https://pub/f/x#k=…)`: the text is the same link, whole already or not
    label = re.fullmatch(r"""[(\["'*_`|~]*\[[*_`]*(https?://[^\s<>()\[\]#?]+)[#?][^\s<>()\[\]#?/]*""", word)
    return bool(label) and s.startswith(label[1], i) and s[i + len(label[1]) : i + len(label[1]) + 1] in "#?"


def _may_go_whole(s: str, i: int) -> bool:
    """True when the link at position `i` of `s` stands on its own (see above)."""
    at = i
    while at and s[at - 1] not in _BLANKS:
        at -= 1
        if i - at > _WORD_MAX:
            return False
    before = s[at:i]
    ok = _OPENING.fullmatch(before) or (
        _WORD_COLON.fullmatch(before) and unicodedata.normalize("NFKC", before) == before
    )
    return bool(ok or _md_label_ok(s, at, i)) and not _inside_other_address(s, i)


_APP_NAME = re.compile(r"[a-z0-9-]{1,63}")

# ORCH-3770: in CommonMark an address inside angle brackets may hold a space or a tab (`[x](<https://other/c?
# https://pub/a/app/>)`, also `[x]: <…>` and an HTML `<a href="… …">`), so an own link after a space can sit
# INSIDE another address and the phone renders one link to the other site. A backslash pair (`\>`) never
# closes such an address.
_ESCAPED = re.compile(r"\\.", re.DOTALL)


def _inside_other_address(s: str, i: int) -> bool:
    """True when position `i` of `s` lies inside an address that began before it on the same line: after an
    unclosed `<` that is not right before `i`, or after a markdown `](` with no `)` yet and something other
    than space or `<` between it and `i`. Then the link at `i` keeps its cut form (safe)."""
    line = s.rfind("\n", 0, i) + 1  # only \n and \r end a markdown line
    line = max(s.rfind("\r", line, i) + 1, line)
    if i - line > _LOOK_BACK:
        return True
    before = _ESCAPED.sub("__", s[line:i])
    lt = before.rfind("<")
    if lt > before.rfind(">") and lt != len(before) - 1:
        return True
    op = before.rfind("](")
    return op != -1 and ")" not in before[op + 2 :] and before[op + 2 :].strip(" \t<") != ""


_MD_DEST = re.compile(r"\](?:\(|:)[ \t]*(?:<((?:\\.|[^<>\\\n])*)>|([^\s<>()]+))")


def _key_in_outside_address(s: str, origin: tuple[str, str], secrets, also=()) -> bool:
    """True when a markdown link address in `s` (`](…)` or `]: …`, angle brackets or bare) carries one of
    `secrets` and does not belong to the publish server `origin` (or one of `also`, the private-network
    address of a private app, ORCH-3999): the second check after keys went back."""
    for m in _MD_DEST.finditer(s):
        dest = m.group(1) if m.group(1) is not None else m.group(2)
        if not any(x in dest for x in secrets):
            continue
        try:
            p = urllib.parse.urlsplit(dest.strip())
            ok = (p.scheme, p.netloc.lower()) in (origin, *also) and not p.username and not p.password
        except ValueError:
            ok = False
        if not ok or any(c.isspace() for c in dest) or "://" in dest.split("://", 1)[-1]:
            return True
    return False


_APP_TOKEN = re.compile(r"apv_[A-Za-z0-9_-]{16,128}")
_KEPT_TOKEN = ("\u2026", "%E2%80%A6", "%e2%80%a6", "...")  # what the ticket file keeps instead of a token


def _app_tokens(root: Path) -> dict:
    """{app name: view token} of the apps this workspace published (publish keeps them since the deploy)."""
    saved = saved_json(net.secrets_dir(root) / "apps" / "view-tokens.json")
    return {
        k: v
        for k, v in saved.items()
        if isinstance(k, str) and _APP_NAME.fullmatch(k) and isinstance(v, str) and _APP_TOKEN.fullmatch(v)
    }


def _file_origins(root: Path) -> list[tuple[tuple[str, str], dict]]:
    """[(origin, {file id: key})]: the files this workspace shared, on its publish server, and the files of
    other workspaces whose whole link a ticket here held (linkkeys.seen), each only on its own address."""
    from orch import linkkeys

    out = {tuple(at.split("://", 1)): keys for at, keys in linkkeys.seen(root)["files"].items() if keys}
    if origin := publish_origin(root):
        if files := saved_json(net.secrets_dir(root) / "files" / "keys.json"):
            out[origin] = {**out.get(origin, {}), **files}
    return list(out.items())


def _app_origins(root: Path) -> list[tuple[tuple[str, str], dict]]:
    """[(origin, {app name: view token})]: the publish server's own address with every app this workspace
    published, then (ORCH-3999) the private-network address publish gave an app that is only on the private
    network (`reach` private: `https://publish.internal.example/a/<name>`, kept in the Publish list next to
    the keys, no token in it), with only that app's token; and the apps of other workspaces whose whole link a
    ticket here held (linkkeys.seen), each only on its own address."""
    from orch import linkkeys

    out: dict[tuple[str, str], dict] = {}
    for at, kept in linkkeys.seen(root)["apps"].items():  # ORCH-6867: links other workspaces shared
        if good := {k: v for k, v in kept.items() if _APP_NAME.fullmatch(k) and _APP_TOKEN.fullmatch(v)}:
            out[tuple(at.split("://", 1))] = good
    origin = publish_origin(root)
    tokens = _app_tokens(root) if origin else {}
    if not tokens:
        return list(out.items())
    out[origin] = {**out.get(origin, {}), **tokens}
    ledger = saved_json(net.secrets_dir(root) / "files" / "shares.json")
    apps = ledger.get("apps")
    for a in apps if isinstance(apps, list) else []:
        if not isinstance(a, dict) or a.get("reach") != "private":
            continue
        name = a.get("name")
        if not isinstance(name, str) or name not in tokens or not isinstance(a.get("url"), str):
            continue
        try:
            u = urllib.parse.urlsplit(a["url"].strip())
        except ValueError:
            continue
        if (
            u.scheme not in ("http", "https")
            or not u.hostname
            or u.username
            or u.password
            or u.query
            or u.fragment
        ):
            continue
        if u.path.rstrip("/") != f"/a/{name}":
            continue
        out.setdefault((u.scheme, u.netloc.lower()), {})[name] = tokens[name]
    return list(out.items())


def _with_token(url: str, origin: tuple[str, str], tokens: dict) -> str:
    """`url` with its view token when it is a link to an app this workspace published on its publish server
    (`/a/<name>/…`, no query or only a kept or matching `token=`), else as is."""
    if not url.isprintable() or any(c.isspace() for c in url):
        return url
    try:
        p = urllib.parse.urlsplit(url)
    except ValueError:
        return url
    if (p.scheme, p.netloc.lower()) != origin or p.username or p.password:
        return url
    m = re.fullmatch(r"/a/([a-z0-9-]{1,63})(/[A-Za-z0-9._~%/-]*)?", p.path)
    if not m or not _plain_app_path(p.path) or (tok := tokens.get(m.group(1))) is None:
        return url  # `~<cap>` is a capability address already: as it is
    if p.query and p.query not in {f"token={k}" for k in (*_KEPT_TOKEN, tok)}:
        return url
    frag = f"#{p.fragment}" if p.fragment else ""
    return f"{origin[0]}://{origin[1]}/a/{m.group(1)}{m.group(2) or '/'}?token={tok}{frag}"


_TOKEN_OR_KEPT = r"(?:\u2026|%[Ee]2%80%[Aa]6|\.\.\.|apv_[A-Za-z0-9_-]{16,128})"


def _plain_app_path(path: str) -> bool:
    """A path that a browser does not move to another app: no `%` escape (`%2e%2e`, `%2f`), no `.` or `..`
    segment, no empty segment and no `~<cap>` address (one already is a capability address)."""
    if "%" in path or "\\" in path or "/~" in path:
        return False
    segs = path.split("/")[1:]
    return not any(x in (".", "..") for x in segs) and "" not in segs[:-1]


def _app_link_rx(origin: tuple[str, str], token: str = _TOKEN_OR_KEPT):
    host = re.escape(f"{origin[0]}://") + "(?i:" + re.escape(origin[1]) + ")"
    # the path never ends in a dot (the end of a sentence); the link ends at a space, an end mark or the end
    return re.compile(
        host + r"/a/(?P<name>[a-z0-9-]{1,63})(?:/(?:[A-Za-z0-9_~%/-]|\.(?=[A-Za-z0-9_~%/-]))*)?"
        rf"(?:\?token=(?P<tok>{token}))?(?:#[A-Za-z0-9_~%/=&-]*)?"
        r"(?![A-Za-z0-9_~%/?#=&-]|\.\S)",
        re.ASCII,
    )


def whole_links(root: Path, obj):
    """A copy of `obj` for this workspace's own paired phones only (ORCH-3539 A1): every link to a file this
    workspace shared gets its key back and every link to an app it published gets its view token, a whole
    link string and a link inside text alike (the word-start guard of ORCH-3346 applies). `obj` itself when
    this workspace shared nothing."""
    out = with_own_link_keys(root, obj, in_text=True)
    groups = [(origin, tokens, _app_link_rx(origin)) for origin, tokens in _app_origins(root)]
    if not groups:
        return out

    def text(o: str) -> str:
        if "/a/" not in o:
            return o
        if not any(c.isspace() for c in o):
            for origin, tokens, _ in groups:
                if (w := _with_token(o, origin, tokens)) != o:
                    return w
        for origin, tokens, rx in groups:
            o = rx.sub(
                lambda m, o=o, origin=origin, tokens=tokens: (
                    _with_token(m.group(0), origin, tokens) if _may_go_whole(o, m.start()) else m.group(0)
                ),
                o,
            )
        return o

    shared = _file_origins(root)
    origin, *also = [*(g[0] for g in groups), *(o for o, _ in shared)]
    secrets = tuple(t for _, tokens, _ in groups for t in tokens.values()) + tuple(
        k for _, files in shared for k in files.values() if isinstance(k, str) and k
    )

    def walk(o):
        if isinstance(o, str):
            w = text(o)
            return o if w != o and _key_in_outside_address(w, origin, secrets, also) else w
        if isinstance(o, dict):
            return {k: walk(v) for k, v in o.items()}
        if isinstance(o, list):
            return [walk(v) for v in o]
        return o

    got = walk(out)
    return obj if got == obj else got


def mask_own_links(root: Path, obj):
    """A copy of `obj` for the outgoing secret scan of a send to this workspace's own paired phones
    (ORCH-3539 A1): the view token of an app THIS workspace published is left out (with its `?token=`)
    only where it sits in a link to exactly that app on this workspace's publish server. Every other
    token, key or secret stays and is still refused by the scan."""
    groups = [
        (tokens, _app_link_rx(origin, r"apv_[A-Za-z0-9_-]{16,128}")) for origin, tokens in _app_origins(root)
    ]
    if not groups:
        return obj

    def hide(m, tokens):
        if m.group("tok") is None or tokens.get(m.group("name")) != m.group("tok"):
            return m.group(0)
        if not _may_go_whole(m.string, m.start()):
            return m.group(0)  # inside another address (ORCH-3770): the token stays and the scan refuses it
        g, a, b = m.group(0), m.start("tok") - m.start(0), m.end("tok") - m.start(0)
        if not _plain_app_path(urllib.parse.urlsplit(g[: a - len("?token=")]).path):
            return g  # an address a browser could move to another app: the token is refused
        return g[: a - len("?token=")] + g[b:]  # only `?token=<that token>` leaves the scanned copy

    def masked(o: str) -> str:
        for tokens, rx in groups:
            o = rx.sub(lambda m, tokens=tokens: hide(m, tokens), o)
        return o

    def walk(o):
        if isinstance(o, str):
            return masked(o) if "apv_" in o else o
        if isinstance(o, dict):
            return {k: walk(v) for k, v in o.items()}
        if isinstance(o, list):
            return [walk(v) for v in o]
        return o

    return walk(obj)


def with_own_link_keys(root: Path, obj, in_text: bool = False):
    """A copy of `obj` in which every string that is a whole link (no space in it) to a shared file whose key
    this workspace has (_file_origins) carries its key again (`#k=<key>`, also where the ticket kept `#k=…`).
    ORCH-2765: for this workspace's own signed-in dashboard (the live page, never a snapshot or a send) and
    the person's own phones, so the shared page opens and a copy of it works. The ticket file keeps the link
    without the key (R5.1). A link whose key is not here stays as it is. `in_text` (ORCH-3339, owner q1): also
    a kept link inside text (a history line, a question, a note: "page: https://…/f/<id>#k=…"), also one cut
    in the middle of its key (`#k=Ab…`), gets its key back, so the person never reads a cut link that does not
    open. The text around it stays (_may_go_whole)."""
    groups = _file_origins(root)
    if not groups:
        return obj
    origins = tuple(o for o, _ in groups)
    secrets = tuple(v for _, files in groups for v in files.values() if isinstance(v, str) and v)
    # re.ASCII: no Unicode case folding (the Kelvin letter K is not a "k") in the host either
    kept = [
        (
            origin,
            files,
            re.compile(
                re.escape(f"{origin[0]}://") + "(?i:" + re.escape(origin[1]) + ")"
                r"/f/[A-Za-z0-9_-]{1,64}/?#k=[A-Za-z0-9_-]*(?:\u2026|%E2%80%A6|\.\.\.)",
                re.ASCII,
            ),
        )
        for origin, files in groups
    ]

    def text(o: str) -> str:
        if "/f/" not in o:
            return o
        if not any(c.isspace() for c in o):
            for origin, files in groups:
                if (whole := _with_key(o, origin, files)) != o:
                    return whole
        if not in_text or "#k=" not in o:
            return o
        w = o
        for origin, files, rx in kept:
            w = rx.sub(
                lambda m, w=w, origin=origin, files=files: (
                    _with_key(m.group(0), origin, files) if _may_go_whole(w, m.start()) else m.group(0)
                ),
                w,
            )
        return o if w != o and _key_in_outside_address(w, origins[0], secrets, origins[1:]) else w

    def walk(o):
        if isinstance(o, str):
            return text(o)
        if isinstance(o, dict):
            return {k: walk(v) for k, v in o.items()}
        if isinstance(o, list):
            return [walk(v) for v in o]
        return o

    return walk(obj)


_ICON = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
_LINK_STATUS = re.compile(r"[a-z0-9][a-z0-9 -]{0,23}")
STATUSES = ("open", "active", "waiting", "ready", "review", "done", "dropped")  # message.schema.json


def attachments(
    root: Path,
    ticket: dict,
    state: dict | None,
    upload: bool = True,
    full: bool = False,
    away: list[dict] | None = None,
    own: bool = False,
) -> list[dict]:
    """Proof files, named artifacts (uploaded), proof links and ticket links, newest first, at most 50.
    full (Load on open, ORCH-3541): the same files (proof marked for the phone, artifacts named in the
    ticket's text), every file with its metadata, under one budget (50 files, 20 MB); every other file of
    the ticket is added to `away` (name, size, why) instead of left out silently. A file not meant for the
    phone (other proof, unnamed artifacts) is read and uploaded there only when the person tapped its name
    (state["asked"], ORCH-5924): why `local` (review ORCH-3625).
    own: the page goes to the person's own signed-in phones only, so the kinds the check can not read whole go
    too (_scan_verdict). Never set for a page that reaches a group, another workspace or a subscriber."""
    tid = ticket["id"]
    at0 = ticket["updated_at"] if _TIME.fullmatch(str(ticket.get("updated_at"))) else tickets.now()
    out: list[dict] = []
    away = away if away is not None else []
    out, asked_ids = _asked_rows(root, ticket, state, away) if full and own and upload else ([], set())
    asked_n = len(out)
    evidence_id = f".orch/tickets/{tid}/evidence/"
    local = [
        _away_row(name, None, at, "local")
        for name, at in (_local_proof(ticket) if full else [])
        if artifact_id("file", evidence_id + name) not in asked_ids
    ]
    sent_bytes = 0  # full: proof and artifacts share one budget (ARTIFACT_BYTES, ATTACHMENTS files)
    for ev in phone_proof(root, ticket):
        at = ev["at"] if _TIME.fullmatch(str(ev.get("at"))) else at0
        if ev.get("type") == "file":
            if artifact_id("file", str(ev.get("ref", ""))) in asked_ids:
                continue
            f = _proof_file(root, tid, ev)
            if full and f:
                if sum(1 for a in out if "blob_id" in a) >= ATTACHMENTS:
                    away.append(_away_row(f[0], len(f[1]), at, "count"))
                    continue
                if own and _too_big_unasked(f[1], f[0]):
                    away.append(_away_row(f[0], len(f[1]), at, "size"))
                    continue
                data, verdict = _full_copy(root, f[1], f[0], photo_ok=True, own=own, state=state)
                if data is None:
                    away.append(_away_row(f[0], len(f[1]), at, _away_why(f[1], f[0], verdict)))
                    continue
                if sent_bytes + len(data) > ARTIFACT_BYTES:
                    away.append(_away_row(f[0], len(f[1]), at, "size"))
                    continue
                f = (f[0], data)
                ok = True
            else:
                ok = bool(f and _scan(root, tid, f[1], f[0], state, photo_ok=True, own=own))
            b = (
                _upload(root, f[1], state, own=own and _own_checked(f[1], f[0]))
                if (f and ok and upload and state is not None)
                else None
            )
            if not b:
                continue
            sent_bytes += len(f[1]) if full else 0
            kind = "image" if Path(f[0]).suffix.lower() in IMAGE_EXT else "file"
            name = _clip(f[0], 255) or "file"
            out.append(
                {
                    "kind": kind,
                    "title": _clip(ev.get("title") or f[0], 200) or name,
                    "blob_id": b["blob_id"],
                    "name": name,
                    "size": b["size"],
                    "at": at,
                    "id": artifact_id("file", str(ev.get("ref", ""))),
                    "rev": hashlib.sha256(f[1]).hexdigest(),
                }
            )
        elif ev.get("type") in ("url", "pr", "commit") and (url := safe_url(ev.get("ref", ""))):
            kind, rev = _url_art(ev["type"], url)
            out.append(
                {
                    "kind": kind,
                    "title": _clip(ev.get("title") or url, 200) or "Link",
                    "url": url,
                    "at": at,
                    "id": artifact_id(ev["type"], str(ev.get("ref", ""))),
                    "rev": rev,
                }
            )
        elif ev.get("type") == "commit" and re.fullmatch(r"[0-9a-f]{7,40}", str(ev.get("ref", ""))):
            pass  # a bare commit sha has no address to open: nothing for the phone to show
    kinds = refs.active_kinds(root) if ticket.get("refs") else []
    for ln in ticket.get("refs") or []:
        if not isinstance(ln, dict) or not (url := safe_url(ln.get("url", ""))):
            continue
        d = refs.describe(ln, kinds)  # same label, icon and status as the dashboard and CLI
        at = ln["at"] if _TIME.fullmatch(str(ln.get("at"))) else at0
        kind, rev = _url_art("link", url)
        a = {
            "kind": kind,
            "title": _clip(ln.get("title") or url, 200) or "Link",
            "url": url,
            "at": at,
            "id": artifact_id("link", str(ln.get("url", ""))),
            "rev": rev,
        }
        a.update(label=_clip(d["label"], 60) or "Link", icon=d["icon"])
        if d["mono"]:
            a["mono"] = d["mono"][:3]
        if d["status"]:
            a["status"] = d["status"]
        out.append(a)
    artifacts = tickets.artifacts_list(root, tid)[:200]
    named = named_artifacts(root, ticket, artifacts)
    mtimes = {a["name"]: a.get("mtime") for a in artifacts}
    sizes = {a["name"]: a.get("size") for a in artifacts}
    if full:  # an artifact the ticket's text does not name stays on the computer: by name only
        local.extend(
            _away_row(a["name"], sizes.get(a["name"]), mtimes.get(a["name"]), "local")
            for a in artifacts
            if a["name"] not in named
            and artifact_id("file", f".orch/tickets/{tid}/artifacts/{a['name']}") not in asked_ids
        )
    artifact_entries = []
    artifact_bytes = sent_bytes
    evidence_hashes = {a["rev"] for a in out if "blob_id" in a}
    slots = max(0, ATTACHMENTS - len(out))
    for name in named:
        if len(artifact_entries) >= slots:
            if not full:
                break
            away.append(_away_row(name, sizes.get(name), mtimes.get(name), "count"))
            continue
        aid = artifact_id("file", f".orch/tickets/{tid}/artifacts/{name}")
        if aid in asked_ids or any(a["id"] == aid for a in out):
            continue
        room = min(tickets.MAX_PROOF_BYTES, ARTIFACT_BYTES - artifact_bytes)
        if room <= 0:
            if full:
                away.append(_away_row(name, sizes.get(name), mtimes.get(name), "size"))
                continue
            break
        try:  # safefile checks the size on the open file (fstat) before it reads: too big = never loaded
            data = safefile.read_ticket_file(root, tid, "artifacts", name, room)
        except safefile.TooLarge:
            if full:
                away.append(_away_row(name, sizes.get(name), mtimes.get(name), "size"))
            continue
        if data is None:
            continue
        if full:
            if own and _too_big_unasked(data, name):
                away.append(_away_row(name, len(data), mtimes.get(name), "size"))
                continue
            # no photo rule: as _scan below (ORCH-3689)
            sent, verdict = _full_copy(root, data, name, own=own, state=state)
            if sent is None:
                away.append(_away_row(name, len(data), mtimes.get(name), _away_why(data, name, verdict)))
                continue
            data = sent
        elif not _scan(root, tid, data, name, state, own=own):
            continue
        sha = hashlib.sha256(data).hexdigest()
        if sha in evidence_hashes:  # the same content is already in the view (evidence or an artifact)
            continue
        b = (
            _upload(root, data, state, own=own and _own_checked(data, name))
            if upload and state is not None
            else None
        )
        if not b:
            continue
        artifact_bytes += len(data)
        evidence_hashes.add(sha)  # artifacts among themselves too
        at = mtimes.get(name)
        artifact_entries.append(
            {
                "kind": "image" if Path(name).suffix.lower() in IMAGE_EXT else "file",
                "title": _clip(name, 200) or "file",
                "blob_id": b["blob_id"],
                "name": _clip(Path(name).name, 255) or "file",
                "size": b["size"],
                "at": at if _TIME.fullmatch(str(at)) else at0,
                "id": aid,
                "rev": sha,
            }
        )
    out.extend(artifact_entries[:slots])
    asked, rest = out[:asked_n], out[asked_n:]
    rest.sort(key=lambda a: a["at"], reverse=True)
    out = asked + rest  # the fetched ones first: never cut off the page that answers the tap
    local.sort(key=lambda a: a.get("at") or "", reverse=True)  # the newest names stay when the list is cut
    away.extend(local)  # after the files meant to go: those rows are kept first when the list is cut
    return pair_previews(out[:ATTACHMENTS])


def _asked_rows(root: Path, ticket: dict, state: dict | None, away: list[dict]) -> tuple[list[dict], set]:
    """(attachments, their ids) for the files the person fetched by a tap (_asked), newest tap first, outside
    the page's budget: each was asked for by name. One that may not go is named in `away` with the reason,
    never `local` (that would say the computer did not understand the tap)."""
    tid, rows, ids = ticket["id"], [], set()
    at0 = ticket["updated_at"] if _TIME.fullmatch(str(ticket.get("updated_at"))) else tickets.now()
    times = {f"artifacts/{a['name']}": a.get("mtime") for a in tickets.artifacts_list(root, tid)}
    for c in ticket.get("checklist") or []:
        for ev in c.get("evidence") or []:
            times.setdefault("/".join(str(ev.get("ref", "")).split("/")[3:]), ev.get("at"))
    for ref in _asked(state, tid):
        folder, _, name = ref.partition("/")
        if ref not in times or folder not in ("evidence", "artifacts"):
            continue  # no longer a file of this ticket
        at = times[ref] if _TIME.fullmatch(str(times[ref])) else at0
        aid = artifact_id("file", f".orch/tickets/{tid}/{ref}")
        try:
            data = safefile.read_ticket_file(root, tid, folder, name, tickets.MAX_PROOF_BYTES)
        except safefile.TooLarge:
            ids.add(aid)
            away.append(_away_row(name, None, at, "size"))
            continue
        if data is None:
            continue
        ids.add(aid)
        sent, verdict = _full_copy(root, data, name, photo_ok=True, own=True, state=state)
        b = (
            _upload(root, sent, state, own=_own_checked(sent, name))
            if sent is not None and state is not None
            else None
        )
        if not b:
            away.append(_away_row(name, len(data), at, "secret" if verdict == "secret" else "unreadable"))
            continue
        shown = _clip(Path(name).name, 255) or "file"
        rows.append(
            {
                "kind": "image" if Path(name).suffix.lower() in IMAGE_EXT else "file",
                "title": _clip(name, 200) or shown,
                "blob_id": b["blob_id"],
                "name": shown,
                "size": b["size"],
                "at": at,
                "id": aid,
                "rev": hashlib.sha256(data).hexdigest(),
            }
        )
    return rows, ids


def pair_previews(atts: list[dict]) -> list[dict]:
    """One result, one thing to open: a page (name.html) and its picture (name.png) that are both in the list.
    The page gets `preview` = the picture's artifact id and is followed directly by the picture; the picture
    stays in the list (an older phone still shows it, a newer one shows it inside the page). Only a PNG that
    is in this very list (already checked and uploaded) can be a preview; each picture belongs to one page.
    The list is cut to its size first, so a preview never names an entry that was cut off."""

    def stem(a: dict) -> str:
        return Path(str(a.get("name", ""))).stem.lower()

    pictures = {
        stem(a): a
        for a in reversed(atts)  # the newest picture of a name wins
        if a.get("kind") == "image" and a.get("id") and str(a.get("name", "")).lower().endswith(".png")
    }
    pair: dict[int, dict] = {}  # id(page) -> its picture
    taken: set[int] = set()
    for a in atts:
        if a.get("kind") != "file" or not a.get("id") or "preview" in a:
            continue
        if not str(a.get("name", "")).lower().endswith((".html", ".htm")):
            continue
        pic = pictures.get(stem(a))
        if pic is not None and id(pic) not in taken:
            pair[id(a)] = pic
            taken.add(id(pic))
    out: list[dict] = []
    for a in atts:
        if id(a) in taken:
            continue  # shown right behind its page
        out.append(a)
        if (pic := pair.get(id(a))) is not None:
            a["preview"] = pic["id"]
            out.append(pic)
    return out


def artifact_title(root: Path, ticket: dict, aid: str, h=None) -> str | None:
    """The title of the proof or link a phone feedback names (by artifact id), or None; `h`, the value hider,
    hides a stored value before the cut."""
    for ev in phone_proof(root, ticket):
        if artifact_id(str(ev.get("type")), str(ev.get("ref", ""))) == aid:
            return _clip(ev.get("title") or Path(str(ev.get("ref", ""))).name, 200, h) or None
    for ln in ticket.get("refs") or []:
        if isinstance(ln, dict) and artifact_id("link", str(ln.get("url", ""))) == aid:
            return _clip(ln.get("title") or ln.get("url", ""), 200, h) or None
    return None


def reference_views(root: Path, ticket: dict, h=None) -> list[dict]:
    """Shared references for the phone; local computer paths never leave this machine. `h`: the value hider
    (built here when not given; none can be built: no references, fail closed)."""
    h = h if h is not None else phone_results.value_hider(root)
    if h is None:
        return []
    out = []
    for ref in (ticket.get("refs") or [])[:ATTACHMENTS]:
        if not isinstance(ref, dict) or ref.get("local"):
            continue
        kind = ref.get("kind")
        if kind in ("ticket", "artifact"):
            tid = ref.get("ticket")
            if not isinstance(tid, str) or not re.fullmatch(r"t_[a-z0-9]{6,16}", tid):
                continue
            row = {"kind": kind, "ticket": tid}
            try:
                other = tickets.load(root, tid)
                row["title"] = _clip(other["title"], 200, h)
                if other.get("status") in STATUSES:
                    row["status"] = other["status"]
            except (Refused, OSError, ValueError, KeyError):
                pass
            if kind == "artifact":
                if safefile._parts(ref.get("name")) is None:
                    continue
                row["name"] = _clip(ref["name"], 240, h)
        elif kind == "file":
            path = ref.get("path")
            if not safefile.file_ref_ok(root, path):
                continue
            row = {"kind": kind, "path": _clip(path, 240, h)}
            line = ref.get("line")
            if type(line) is int and line > 0:
                row["line"] = line
        else:
            url = _url(ref.get("url", ""), h)
            if not url or not isinstance(kind, str) or not refs.KIND_RE.fullmatch(kind):
                continue
            row = {"kind": kind, "url": url, "title": _clip(ref.get("title") or url, 200, h)}
        out.append(row)
    return out


def _without_delivery(text: str, *, task: bool = False) -> str:
    """Remove only whole result-delivery sentences or a whole phone-delivery task."""
    destination = r"(?:back )?to (?:the |your )?phones?(?: via (?:the )?relay)?"
    if task and re.fullmatch(
        rf"(?:send|deliver) (?:the |your )?results? {destination}[.!?]?", text.strip(), re.I
    ):
        return ""
    cleaned = re.sub(
        rf"(^|(?<=[.!?])\s+|\n+)(?:the )?results? (?:was |were |is )?"
        rf"(?:sent|delivered) {destination}(?:[.!?](?=\s|$)|$)",
        "",
        text,
        flags=re.I,
    )
    return cleaned.strip() if cleaned != text else text


def _shown_checklist(ticket: dict) -> list[dict]:
    return [
        dict(c, text=text)
        for c in ticket.get("checklist") or []
        if (text := _without_delivery(c.get("text", ""), task=True)) or not c.get("text")
    ]


def shown_summary(ticket: dict, h=None) -> str:
    """The line the phone shows on top of the ticket chat: the summary, else the ticket's note (what the
    person asked for), so a fresh ticket made on the dashboard never shows an empty chat. Secrets cut (and
    stored key values, with the value hider `h`)."""
    summary = str(ticket.get("summary") or "").strip()
    note = str(ticket.get("note") or "").strip()
    summary = _without_delivery(summary)
    text = summary or note
    return _clip(text, 200, h) if text else ""


def _view_step(c: dict, h) -> dict:
    step = {"text": _clip(c.get("text", ""), 500, h) or "Task", "done": bool(c.get("done"))}
    if c.get("wont_do") and not step["done"]:  # a person's "Won't do": struck through on the phone
        step["wont_do"] = True
        if reason := _clip(str(c.get("reason") or ""), 200, h):
            step["reason"] = reason
    return step


_DUE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}(T[0-9]{2}:[0-9]{2})?")


def _status(ticket: dict) -> str:
    s = ticket.get("status", "open")
    return s if s in STATUSES else "open"


CHAT_KEEP = (
    20  # chat lines kept in the phone's history window even when newer plain lines would push them out
)


def _tail(lines: list[dict]) -> list[dict]:
    """The phone's history window (at most HISTORY lines, oldest first): the newest CHAT_KEEP chat lines are
    kept first, so a ticket chat on the phone does not lose its messages while a helper writes many plain
    lines; the rest of the window is the newest plain lines."""
    if len(lines) <= HISTORY:
        return lines
    idx = [i for i, e in enumerate(lines) if e.get("chat_message") is True][-CHAT_KEEP:]
    keep = set(idx)
    for i in range(len(lines) - 1, -1, -1):
        if len(keep) >= HISTORY:
            break
        keep.add(i)
    return [lines[i] for i in sorted(keep)]


def _chat_fields(entry: dict, line: dict, h) -> dict:
    """A chat line (`chat_message: true`) is a real message: the phone's ticket chat shows it as a bubble with
    its stable id (so a relay copy of the same message is shown once) and the typed name, if any. The name is
    shown as typed and marked "not signed in" on the phone; it proves nothing (contracts/history.md
    "Chat lines")."""
    if entry.get("chat_message") is not True:
        return line
    line["chat"] = True
    mid = entry.get("id")
    if isinstance(mid, str) and tickets.CHAT_LINE_ID_RE.fullmatch(mid):
        line["id"] = mid
    try:
        name = tickets.clean_by_name(entry.get("by_name")) if isinstance(entry.get("by_name"), str) else None
    except Refused:  # a hand-edited line with a name too long: shown without it
        name = None
    if name and (name := _clip(name, 60, h)):
        line["name"] = name
    return line


def _closed_view(ticket: dict, running: bool, done: int, total: int) -> dict:
    """The full view when stored key values can not be hidden (no value hider) or a text still holds one
    after hiding: no text from the ticket at all (fail closed), only counts and the status."""
    return {
        "title": "Ticket",
        "status": _status(ticket),
        "running": running,
        "checklist": [],
        "done": done,
        "total": total,
        "history_tail": [],
        "attachments": [],
    }


_PREPARE_STATES = ("waiting", "preparing", "prepared", "not_prepared")
FOUND_SOURCES = 10  # the phone shows at most this many sources of What I found (the ticket keeps up to 20)


def _prepare_view(ticket: dict) -> dict | None:
    """Where Prepare stands on a saved ticket in Backlog (ORCH-738, ORCH-742): only while it is open."""
    p = ticket.get("prepare")
    if ticket.get("status") != "open" or not isinstance(p, dict) or p.get("state") not in _PREPARE_STATES:
        return None
    out = {"state": p["state"]}
    if _TIME.fullmatch(str(p.get("at") or "")):
        out["at"] = p["at"]
    return out


def _found_view(ticket: dict, h) -> dict | None:
    """What I found (ORCH-740) for the phone's What I found row (ORCH-742): written by a helper, so every text
    goes through the scrub and the value hider, and links only as safe http(s) addresses."""
    f = ticket.get("found")
    if not isinstance(f, dict):
        return None
    sources = []
    for s in f.get("sources") or []:
        if not isinstance(s, dict) or not isinstance(s.get("name"), str):
            continue
        name = _clip(s["name"], 120, h)
        if not name:
            continue
        item: dict = {"name": name, "opened": s.get("opened") is True}
        if isinstance(s.get("link"), str) and (link := _url(s["link"], h)) and len(link) <= 500:
            item["link"] = link
        for key, n in (("lines", 300), ("why", 200)):
            if isinstance(s.get(key), str) and (text := _clip(s[key], n, h)):
                item[key] = text
        sources.append(item)
    # the ones it could not open first: they need the person, so a cut never drops them
    sources = sorted(sources, key=lambda x: x["opened"])[:FOUND_SOURCES]
    facts = [t for x in (f.get("facts") or [])[:10] if isinstance(x, str) and (t := _clip(x, 300, h))]
    if not sources and not facts:
        return None
    out: dict = {"sources": sources, "facts": facts}
    if _TIME.fullmatch(str(f.get("at") or "")):
        out["at"] = f["at"]
    return out


def build(root: Path, ticket: dict, atts: list[dict], h=None, extra: dict | None = None) -> dict:
    """The full view. Every text goes through the scrub and the value hider `h` (built here when not given):
    a stored key value never leaves, also in prose without a label. No value hider, or a value still in the
    finished view: _closed_view (fail closed)."""
    ticket = history.shown_ticket(root, ticket)  # EVERY person field as this machine can prove it
    checklist = _shown_checklist(ticket)
    done, wont, total = tickets.checks_split({"checklist": checklist})
    h = h if h is not None else phone_results.value_hider(root)
    agent, running = _agent(root, ticket, h)
    if h is None:
        return _closed_view(ticket, running, done, total)
    from orch import group_authors

    hist, named = [], group_authors.member_marker(root, ticket)
    for entry in _tail(history.lines(root, ticket)):  # an unproven synced author is the sync role here
        if internal_wakeup(entry) or _ADMIN_NOTE.match(str(entry.get("text", ""))):
            continue
        # Ticket history has no verified relay sender; raw labels cannot name a phone.
        raw = str(entry.get("text", ""))
        text = _clip(tickets.history_line(raw, ticket.get("checklist") or []), 1000, h)
        if not text:
            continue
        at = str(entry.get("at") or "")
        if not _TIME.fullmatch(at):
            continue
        who, role = _who(entry.get("by", ""), h)
        hist.append(named(_chat_fields(entry, {"at": at, "who": who, "role": role, "text": text}, h), entry))
    view: dict = {
        "title": _clip(ticket.get("title", ""), 200, h) or "Ticket",
        "status": _status(ticket),
        "running": running,
        "checklist": [_view_step(c, h) for c in checklist[:200]],
        "done": done,
        "total": total,
        "history_tail": hist,
        "attachments": atts,
    }
    if running and (now := _run_view(root, ticket, h)):
        view["run"] = now
    if wont:
        view["wont_do"] = wont  # steps a person declined; "done" counts only steps done with proof
    if ticket.get("started") is True:
        view["started"] = True
    if shared_refs := reference_views(root, ticket, h):
        view["refs"] = shared_refs
    if agent:
        view["agent"] = agent
    if summary := shown_summary(ticket, h):
        view["summary"] = summary
    if _DUE.fullmatch(str(ticket.get("due") or "")):  # YYYY-MM-DD or YYYY-MM-DDTHH:MM, as the schema says
        view["due"] = ticket["due"]  # full snapshots only: light_view never has it
    if prep := _prepare_view(ticket):
        view["prepare"] = prep  # full snapshots only, as due
    if found := _found_view(ticket, h):
        view["found"] = found  # full snapshots only, as due
    view["keeps_keys"] = True  # ORCH-3550: a key kept on the own phone (ext.keep_key) never lands in a file
    try:
        results = phone_results.prepare(root, result_candidates(root, ticket), h)
    except Exception:  # whatever is wrong with a result: the snapshot goes without results
        results = []
    if results:
        view["results"] = results  # full snapshots only: light_view never has them
    for k, v in (extra or {}).items():  # Load on open (ORCH-3541): away, files_total
        if v or v == 0:
            view[k] = v
    try:
        hidden_already = h.hide_json(view) == view  # names, agent, attachments given by the caller too
    except ValueError:
        hidden_already = False
    if not hidden_already:
        return _closed_view(ticket, running, done, total)
    return fit(view)


def fit(view: dict) -> dict:
    """Shrink under BUDGET: oldest history lines, then oldest attachments, then long task texts."""
    while size_of(view) > BUDGET and view["history_tail"]:
        view["history_tail"].pop(0)
    while size_of(view) > BUDGET and view.get("away"):
        view["away"].pop()  # files on the computer only: the list says how many there are (files_total)
    while size_of(view) > BUDGET and view["attachments"]:
        view["attachments"].pop()
    while size_of(view) > BUDGET and view.get("refs"):
        view["refs"].pop()
    while size_of(view) > BUDGET and (view.get("found") or {}).get("sources"):
        view["found"]["sources"].pop()  # the read ones go first (sorted last); Could not open stays longest
    for n in (120, 40):
        if size_of(view) > BUDGET:
            for c in view["checklist"]:
                c["text"] = c["text"] if len(c["text"]) <= n else c["text"][: n - 1] + "…"
    while size_of(view) > BUDGET and len(view.get("results") or []) > 1:
        view["results"].pop()  # the oldest first; the newest is never dropped
    while size_of(view) > BUDGET and view["checklist"]:
        view["checklist"].pop()
    return view


def view_for(root: Path, tid: str, full: bool = False, own: bool = False) -> dict | None:
    """The snapshot of a ticket now (uploads proof files on the way). None when the ticket can't be read, or
    when no value hider can be built (stored key values could not be hidden: the text goes without a view).
    full (Load on open, ORCH-3541): the files meant for the phone, every other file listed in `away`.
    own: only for a page that goes to the person's own signed-in phones (attachments)."""
    try:
        ticket = tickets.load(root, tid)
    except (Refused, ValueError, KeyError, OSError):
        return None
    if (
        tickets.hidden_kind(ticket) == tickets.SPACE_LEAD
    ):  # ORCH-4228: a Space's chat: its lines, never a file
        from orch import phone_spaces

        return phone_spaces.view(root, ticket)
    h = phone_results.value_hider(root)
    if h is None:
        return None
    state = load_state(root)
    away: list[dict] = []
    atts = attachments(root, ticket, state, full=full, away=away, own=own)  # uploads: never under the lock

    def merge(st):
        st["blobs"].update(state["blobs"])
        skipped = st.setdefault("secret_skipped", [])
        skipped.extend(key for key in state.get("secret_skipped", []) if key not in skipped)
        del skipped[:-200]

    update_state(root, merge)
    extra = None
    if full:
        n_files = sum(
            1
            for c in ticket.get("checklist") or []
            for ev in c.get("evidence") or []
            if ev.get("type") == "file"
        )
        extra = {"away": away[:ATTACHMENTS], "files_total": n_files + len(tickets.artifacts_list(root, tid))}
    return build(root, ticket, atts, h, extra)


def queue_load(root: Path, tid: str, phone: str, mid: str, file=None) -> str:
    """Load on open (ORCH-3541): a phone asked for the full page of a ticket here. Kept for sync_loads,
    which answers outside the relay lock (uploads take time). One entry per ticket, phone and file (newest ask
    wins). file (ORCH-5924): {name, at?} of the row in `away` the person tapped. Returns the inbox note."""
    if not (re.fullmatch(r"t_[a-z0-9]{6,16}", tid) and re.fullmatch(r"ph_[a-z0-9]{10}", phone)):
        return "refused: not a load"
    ask = None
    if isinstance(file, dict) and isinstance(file.get("name"), str) and 0 < len(file["name"]) <= 255:
        ask = {"name": file["name"], **({"at": file["at"]} if isinstance(file.get("at"), str) else {})}

    def add(st):
        loads = [
            x
            for x in st.get("loads") or []
            if isinstance(x, dict) and (x.get("ticket"), x.get("phone"), x.get("file")) != (tid, phone, ask)
        ]
        new = {"ticket": tid, "phone": phone, "message": mid, "at": time.time()}
        loads.append({**new, "file": ask} if ask else new)
        st["loads"] = loads[-50:]

    update_state(root, add)
    return f"load of {tid} asked"


def sync_loads(root: Path, now: float | None = None) -> list[str]:
    """Answer the loads phones asked for (queue_load): the full page of each ticket, with every file it may
    send and the rest as `away`, to that phone (with the relay serving §12 it reaches all of the person's
    devices as the ticket's newest snapshot). At most LOAD_MAX per pull, oldest first; one older than LOAD_AGE
    is dropped. A ticket that is not here (or not one phones get) is answered with nothing: the phone stops
    waiting and says it could not load it. A tapped file (ORCH-5924) joins the page that answers the tap, or
    stands in `away` with the reason it may not go. Returns the ticket ids sent."""
    from orch import relay

    now = time.time() if now is None else now
    state = load_state(root)
    queued = [x for x in state.get("loads") or [] if isinstance(x, dict)]
    if not queued:
        return []
    fresh = [x for x in queued if now - float(x.get("at") or 0) <= LOAD_AGE]
    take, sent, taken = fresh[:LOAD_MAX], [], set()
    phones = {p.get("id") for p in relay._read_dir(root).get("phones", [])}
    recent = state.get("load_sent") if isinstance(state.get("load_sent"), dict) else {}
    just_sent: dict[str, list] = {}
    started = time.monotonic()
    for x in take:
        tid, ph = str(x.get("ticket")), str(x.get("phone"))
        if ph not in phones or not _loadable(root, state, tid, ph):
            taken.add(x.get("message"))  # refused: answered with nothing, never kept
            continue
        key = f"{tid} {ph}"
        lead = _space_chat(root, tid)  # its lines are not all on the ticket: never skipped as unchanged
        rev = None if lead else _ticket_rev(root, tid)
        if (
            not x.get("file")
            and _sent_lately(recent.get(key), now)
            and rev is not None
            and recent[key][1] == rev
        ):
            # ORCH-3689: that phone got this page moments ago and the ticket has not changed since (every
            # other snapshot of it goes out on a change, so it is still the newest one on the relay): no
            # second read and scan of up to 50 files / 20 MB
            taken.add(x.get("message"))
            continue
        if x.get("file"):
            _ask(root, tid, x["file"])
        view = view_for(root, tid, full=True, own=True)
        if not view:
            continue  # can't build it now (no value hider): tried again next pull, until LOAD_AGE
        try:
            _send_load(root, ph, tid, view)
        except Refused as e:
            if relay._unreachable(e):
                break  # the relay is away: the next pull tries again (until LOAD_AGE)
            taken.add(x.get("message"))  # ORCH-3994: refused for good: answered, the loads behind it go on
            continue
        taken.add(x.get("message"))
        sent.append(tid)
        if lead:
            from orch import phone_spaces

            phone_spaces.opened(root, tid, ph, view)
        just_sent[key] = [now + (time.monotonic() - started), rev]  # from when it went

    def drop(st):  # only what was answered or refused here, and the old ones; a newer ask stays
        st["loads"] = [
            x
            for x in st.get("loads") or []
            if isinstance(x, dict)
            and x.get("message") not in taken
            and now - float(x.get("at") or 0) <= LOAD_AGE
        ]
        old = st.get("load_sent") if isinstance(st.get("load_sent"), dict) else {}
        kept = {k: v for k, v in old.items() if _sent_lately(v, now)}
        kept.update(just_sent)
        if kept:
            st["load_sent"] = kept
        else:
            st.pop("load_sent", None)

    update_state(root, drop)
    return sent


def _ask(root: Path, tid: str, file: dict) -> None:
    """Remember the tapped file: from now on it is on the page of this ticket on the person's phones."""
    refs = _asked_refs(root, tickets.load(root, tid), file)

    def put(st):
        kept = st.get("asked") if isinstance(st.get("asked"), dict) else {}
        mine = list(dict.fromkeys([*refs, *_asked(st, tid)]))[:ASKED_KEEP]
        kept.pop(tid, None)
        kept[tid] = mine  # the newest ticket last: the oldest ones go first
        st["asked"] = dict(list(kept.items())[-ASKED_TICKETS:])

    if refs:
        update_state(root, put)


def _sent_lately(rec, now: float) -> bool:
    """A load_sent record ([when, ticket updated_at]) younger than LOAD_COOLDOWN (a clock set back: not)."""
    return (
        isinstance(rec, list)
        and len(rec) == 2
        and isinstance(rec[0], (int, float))
        and 0 <= now - rec[0] < LOAD_COOLDOWN
    )


def _ticket_rev(root: Path, tid: str) -> str | None:
    """A hash of the whole ticket (updated_at counts whole seconds: a change in the same second would hide),
    or None when it can't be read (then never skipped)."""
    try:
        t = tickets.load(root, tid)
        return hashlib.sha256(json.dumps(t, sort_keys=True, default=str).encode()).hexdigest()[:16]
    except Exception:
        return None


def _send_load(root: Path, ph: str, tid: str, view: dict) -> None:
    """Send one loaded page. ORCH-3994: when the relay no longer has a blob the page names (404), the cached
    ids are forgotten and the page is built and sent once more with fresh uploads (as relay.send_text does for
    an update), so the same dead blob is never named again."""
    from orch import relay

    try:
        relay.send_text(root, ph, NEW_TEXT, tid, "note", view=view)
    except Refused as e:
        ids = blob_ids_in(view)
        if getattr(e, "status", None) != 404 or not ids or not re.search(r"blob|attachment", str(e), re.I):
            raise
        forget_blobs(root, blob_ids=ids)
        fresh = view_for(root, tid, full=True, own=True)
        if not fresh:
            raise
        relay.send_text(root, ph, NEW_TEXT, tid, "note", view=fresh)


def _space_chat(root: Path, tid: str) -> bool:
    """The chat of an open Space (ORCH-4228): the phone knows it from the Space list, not from a listing."""
    from orch import phone_spaces

    try:
        return phone_spaces.lead_space(root, tickets.load(root, tid)) is not None
    except (Refused, ValueError, KeyError, OSError):
        return False


def _loadable(root: Path, state: dict, tid: str, phone: str) -> bool:
    """A ticket this phone may get the page of: one this workspace already listed on it (sync_open, a
    result or question to the phones), that the phones follow or that a search of this phone found
    (ORCH-5923), never a hidden one."""
    from orch import phone_find, relay

    if _space_chat(root, tid):
        return True
    listed = tid in set((state.get("synced") or {}).get(phone) or []) or tid in (state.get("tickets") or {})
    found = phone_find.was_found(state, tid, phone)
    if not (listed or found) or relay._is_general(root, tid):
        return False
    try:
        t = tickets.load(root, tid)
        # found once and made hidden since: it stays here
        return t.get("id") == tid and (listed or not tickets.is_hidden(t))
    except (Refused, ValueError, KeyError, OSError):
        return False


def _tasks_sig(ticket: dict, root: Path | None = None) -> str:
    """What the phone's snapshot depends on: tasks, status, whether an agent runs now (so "<agent> is
    working" on the phone ends when the agent stops, not only when a task changes) and the newest chat
    line."""
    items = [
        [c.get("text"), bool(c.get("done")), *([True] if c.get("wont_do") else [])]
        for c in ticket.get("checklist") or []
    ]
    running = _agent(root, ticket)[1] if root is not None else None
    data = [items, ticket.get("status"), running]
    if ticket.get("started") is True:
        data.append(True)
    # the newest chat line: a message in the ticket's chat (helper or person) reaches the phone right away
    last_chat = history.last_chat_id(ticket)
    if last_chat:
        data.append(last_chat)
    prep, found = (
        ticket.get("prepare"),
        ticket.get("found"),
    )  # ORCH-742: Preparing / Prepared and What I found
    if isinstance(prep, dict) or isinstance(found, dict):
        # the whole What I found (a change without a new time re-sends too); default=str keeps odd values
        data.append(
            [
                prep.get("state") if isinstance(prep, dict) else None,
                found if isinstance(found, dict) else None,
            ]
        )
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _quiet_sig(ticket: dict) -> str:
    """What sends a quiet full copy (ORCH-3535, B2): the newest chat line (a helper's answer in the
    ticket's chat reaches the phone at once) and Preparing / What I found. Steps, status and the running
    agent are left out: the light update carries status and running; results, failures and questions bring
    their own copy."""
    prep, found = ticket.get("prepare"), ticket.get("found")
    data = [
        history.last_chat_id(ticket),
        prep.get("state") if isinstance(prep, dict) else None,
        found if isinstance(found, dict) else None,
    ]
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()[:16]


def remember(root: Path, tid: str, to: str) -> None:
    """The phone follows this ticket now: later task changes go to `to` quietly."""
    if not (to == "phones" or to.startswith("ph_")):
        return
    try:
        ticket = tickets.load(root, tid)
    except (Refused, ValueError, KeyError, OSError):
        return
    sig, status, quiet = _tasks_sig(ticket, root), ticket.get("status"), _quiet_sig(ticket)
    running = _light_run(root, ticket)

    phones = _paired(root) if to == "phones" else [to]

    def put(state):
        state["tickets"][tid] = {"to": to, "sig": sig, "at": time.time(), "status": status, "quiet": quiet}
        for ph in phones:  # the phone has a chat for the ticket now: sync_open skips it, light updates follow
            _listed_now(state, ticket, ph, time.time(), running)

    with contextlib.suppress(Refused):  # the message went out already: a busy state file never makes it fail
        update_state(root, put)


LIGHT_DEBOUNCE = 5  # seconds between two light updates of one ticket


def _light_sig(ticket: dict, running: bool | str | None = None) -> str:
    """What a light update carries. `running` (an agent works on it now) counts since ORCH-3535: a full copy
    no longer goes when the agent starts or stops, so "<agent> is working" ends through the light update."""
    data = [
        ticket.get("status"),
        ticket.get("title"),
        shown_summary(ticket),
        ticket.get("started") is True,
        bool(ticket.get("waiting_on")),
    ]
    if running is not None:
        data.append(running if isinstance(running, str) else bool(running))
    return hashlib.sha256(json.dumps(data).encode()).hexdigest()[:16]


def light_view(root: Path, ticket: dict) -> dict:
    """A LIGHT ticket_view (`light: true`): title, status, started, running, summary, agent, updated_at only.
    The phone overlays these on its last full snapshot. No questions, no checklist, history or files. Texts
    pass the scrub and the value hider; without a value hider (or a stored value still in it) Refused: the
    light update is not sent (sync_light backs off), never sent with a value or with a blank title."""
    ticket = history.shown_ticket(root, ticket)  # as in build
    h = phone_results.value_hider(root)
    if h is None:
        raise Refused("Stored key values can't be hidden right now, so no light update was sent.")
    agent, running = _agent(root, ticket, h)
    view: dict = {
        "light": True,
        "title": _clip(ticket.get("title", ""), 200, h) or "Ticket",
        "status": _status(ticket),
        "running": running,
    }
    if running and (now := _run_view(root, ticket, h)):
        view["run"] = now
    if ticket.get("started") is True:
        view["started"] = True
    if agent:
        view["agent"] = agent
    if summary := shown_summary(ticket, h):
        view["summary"] = summary
    at = str(ticket.get("updated_at") or "")
    if _TIME.fullmatch(at):
        view["updated_at"] = at
    if h.hide_json(view) != view:
        raise Refused("A stored key value is in this ticket's text, so no light update was sent.")
    return view


LIGHT_MAX = 20  # light sends per pull
LIGHT_BACKOFF = (15, 30, 60, 120)  # seconds before a refused phone is tried again (then the last one)


def _paired(root: Path) -> list[str]:
    from orch import relay

    phones = relay._read_dir(root).get("phones", [])
    return [p["id"] for p in phones if str(p.get("id", "")).startswith("ph_")]


def _listed_now(state: dict, ticket: dict, ph: str, now: float, running: bool | str | None = None) -> None:
    """A message with this ticket reached phone `ph`: the phone lists it now (its list is the newest update
    per ticket), so it gets light updates from here on. The relay took a message for `ph`, so a light backoff
    of that phone ends too (a passing refusal must not keep a phone's list stale for long)."""
    if not ph.startswith("ph_"):
        return
    got = state.setdefault("synced", {}).setdefault(ph, [])
    if ticket["id"] not in got:
        got.append(ticket["id"])
        got.sort()
    _set_light_baseline(state, ticket, ph, now, running)
    state.setdefault("light_phone", {}).pop(ph, None)


def _set_light_baseline(
    state: dict, ticket: dict, ph: str | None, now: float, running: bool | str | None = None
) -> None:
    """The phone got a full view of this ticket now: what it carried is the baseline for light updates."""
    if ph and ph.startswith("ph_"):
        state.setdefault("light", {}).setdefault(ticket["id"], {})[ph] = {
            "sig": _light_sig(ticket, running),
            "at": now,
        }


def sync_light(root: Path, now: float | None = None) -> list[tuple[str, str]]:
    """Every ticket a phone lists (any ticket update reached that phone: sync_open's full view, an update to
    the phone or to all phones) gets a LIGHT quiet update when its status, title, summary, started or waiting
    flag changes: kind note, never pushed, no question content. State is per phone. At most LIGHT_MAX sends
    per pull; a refusal backs only that phone off (15 s growing to at most 2 min, and any message the relay
    takes for the phone ends it); phones that were unpaired are forgotten.
    Returns (phone, ticket id) pairs."""
    from orch import relay

    now = time.time() if now is None else now
    paired = {
        p["id"] for p in relay._read_dir(root).get("phones", []) if str(p.get("id", "")).startswith("ph_")
    }
    # which tickets exist: the index rows; read in full only the tickets a paired phone lists (ORCH-1622)
    rows = ticketindex.rows(root)
    known = {r["id"] for r in rows}
    # ORCH-3994: and only the open ones and those done lately (as sync_open lists them): `synced` keeps every
    # ticket a phone was ever given (a load of an old one still works), so reading it all grew every pull
    recent = {r["id"] for r in rows if _is_recent(r, now)}
    before = load_state(root)
    listed_ids = {tid for ph, ids in before.get("synced", {}).items() if ph in paired for tid in ids}
    all_ = ticketindex.load(root, sorted(listed_ids & recent))
    running = {tid: _light_run(root, t) for tid, t in all_.items()}  # read before the lock
    due: list[tuple[str, str, dict, str]] = []

    def claim(state):
        light = state.setdefault("light", {})
        listed = {(tid, ph) for ph, ids in state.get("synced", {}).items() for tid in ids if ph in paired}
        for tid in [k for k in light if k not in known]:  # deleted tickets
            del light[tid]
        for tid in list(light):  # no longer listed to a paired phone
            for ph in [x for x in light[tid] if (tid, x) not in listed]:
                del light[tid][ph]
            if not light[tid]:
                del light[tid]
        backoff = state.setdefault("light_phone", {})
        for ph in [x for x in backoff if x not in paired]:
            del backoff[ph]
        for tid, ph in sorted(listed):
            t = all_.get(tid)
            if t is None or len(due) >= LIGHT_MAX or now < backoff.get(ph, {}).get("retry", 0):
                continue
            sig, rec = _light_sig(t, running.get(tid)), light.setdefault(tid, {}).get(ph)
            if rec is None:  # first sight: what the listing carried is the baseline
                light[tid][ph] = {"sig": sig, "at": now}
            elif (
                rec.get("sig") != sig
                and now - rec.get("at", 0) >= LIGHT_DEBOUNCE
                and now >= rec.get("retry", 0)
            ):
                due.append((ph, tid, t, rec.get("sig")))
                rec.update(sig=sig, at=now)

    update_state(root, claim)
    sent: list[tuple[str, str]] = []
    bad_phones: set[str] = set()
    for i, (ph, tid, t, _before) in enumerate(due):
        if ph in bad_phones:
            continue
        try:
            relay.send_text(root, ph, f"Status: {_status(t)}", tid, "note", view=light_view(root, t))
            sent.append((ph, tid))
            if ph in (load_state(root).get("light_phone") or {}):  # recovered: forget the backoff
                update_state(root, lambda st, ph=ph: st.get("light_phone", {}).pop(ph, None))
            continue
        except Refused:
            pass

        rest = tuple(d for d in due[i:] if d[0] == ph)

        def undo(st, bad=ph, rest=rest):
            for ph2, tid2, _t, before2 in rest:  # unsent ones go again later (no new sig, so nothing is lost)
                if rec := st.get("light", {}).get(tid2, {}).get(ph2):
                    rec.update(sig=before2, at=0)
            b = st.setdefault("light_phone", {}).setdefault(bad, {})
            b["fails"] = b.get("fails", 0) + 1
            b["retry"] = now + LIGHT_BACKOFF[min(b["fails"], len(LIGHT_BACKOFF)) - 1]

        with contextlib.suppress(Refused):
            update_state(root, undo)
        bad_phones.add(ph)  # this phone waits for its backoff; the other phones still get theirs
    return sent


FINISHED = ("review", "done")


def result_text(ticket: dict, h) -> str:
    """The pushed "it is finished" text: the title, then where things stand; scrubbed and value-hidden (`h`,
    phone_results.value_hider). relay.send_text hides nothing itself. No value hider (None): the word only,
    fail closed."""
    word = "Ready for your review" if ticket.get("status") == "review" else "Done"
    if h is None:
        return word
    text = f"{word}: {_clip(ticket.get('title', ''), 120, h)}"
    if summary := _without_delivery(ticket.get("summary") or ""):
        text += f"\n{_clip(summary, 400, h)}"
    return text


def _just_finished(prev, ticket: dict) -> bool:
    return prev is not None and prev not in FINISHED and ticket.get("status") in FINISHED


RESULT_MAX_CLAIMS = 3  # claims per review round after definite refusals
RESULT_LEASE = 30  # seconds an unsent result record is left to the pass that claimed it before a retry


def _claim_result(state: dict, tid: str, to: str) -> dict | None:
    """The ONE place that decides a result goes out (called under the state lock): a small outbox entry
    {mid, nonce, to, at, sent} per (ticket, review round). Returns the new entry, or None when this round
    already has one (sent, or claimed and still to be retried by _retry_results). The entry keeps its message
    id, so every retry sends the same message and the relay drops a duplicate. It is dropped when the ticket
    is seen outside Review/Done (a new round: an unsent result is dropped when the ticket leaves Review/Done)
    or on a definite refusal (compare-and-set on the nonce, at most RESULT_MAX_CLAIMS times per round)."""
    from orch import relay

    results = state.setdefault("results", {})
    if tid in results:
        return None
    if state.get("result_refused", {}).get(tid, 0) >= RESULT_MAX_CLAIMS:
        return None  # the relay refused this round's result for good several times: stop asking
    rec = {
        "mid": relay.new_id(),
        "nonce": f"{os.getpid()}-{time.monotonic_ns()}",
        "to": to,
        "at": time.time(),
        "sent": False,
    }
    results[tid] = rec
    return rec


def _retry_results(state: dict, all_: list, skip: set, get=None) -> list[tuple]:
    """Unsent result entries of tickets still in Review/Done (a crash, an ambiguous error or a bug kept
    them): due again with the same message id, never lost. The lease keeps two passes off one entry.
    `all_`: tickets or index rows; `get(id)` gives the whole ticket of a row (None: not readable now)."""
    out, now = [], time.time()
    for t in all_:
        rec = state.get("results", {}).get(t["id"])
        if not rec or rec.get("sent") or t["id"] in skip or t.get("status") not in FINISHED:
            continue
        if now - rec.get("at", 0) < RESULT_LEASE:
            continue
        whole = get(t["id"]) if get is not None else t
        if whole is None:
            continue
        rec["at"] = now
        out.append((t["id"], rec["to"], whole, rec, None, None))
    return out


def _definite_refusal(e: Refused) -> bool:
    """The relay said no for good: 400-499 except 408 and 429. A 5xx (also 502/503), a timeout or no status
    may have been stored, so those keep the entry."""
    status = getattr(e, "status", None)
    return isinstance(status, int) and 400 <= status < 500 and status not in (408, 429)


def sync(root: Path, now: float | None = None) -> list[str]:
    """Snapshots for followed tickets that got a new chat line or What I found (_quiet_sig), at most one per
    ticket every DEBOUNCE seconds (a change in between waits for the next pull). A change of steps, status or
    the running agent alone sends nothing here (ORCH-3535, B2: sync_light tells status). Quiet (kind note,
    never pushed), except when the ticket just moved to Review or Done: then a pushed `result` (fb11), unless
    the agent sent one itself (remember() then already saw the new status). A ticket nobody follows yet
    that moves to Review or Done sends its result to the person's devices too (D3, ORCH-2833: always all
    devices, no Mobile mode; the person mutes on the phone). In quiet hours such a result is claimed but waits
    (ORCH-5553): the first pass after them sends it, unless the ticket left Review or Done meanwhile. A ticket
    in Review that needs nothing from the person yet waits the same way (_review_waits). Returns the
    ticket ids sent."""
    from orch import notify, relay

    now = time.time() if now is None else now
    hush = notify.in_quiet(root)
    waits = _review_waits(root, now)  # in Review, but nothing needs the person yet
    # every ticket's status from the index rows; read in full only the followed tickets and the ones that go
    # out (ORCH-1622: every ticket was read, minutes at 10,000)
    all_ = ticketindex.rows(root)
    known = {r["id"] for r in all_}
    full = ticketindex.load(root, [tid for tid in load_state(root)["tickets"] if tid in known])

    def get(tid: str) -> dict | None:
        if tid not in full and tid in known:
            full.update(ticketindex.load(root, [tid]))
        return full.get(tid)

    due: list[tuple] = []  # (ticket id, to, ticket, finished just now, status before, claimed sig or None)

    def claim(state):
        # under the lock: decide what goes out and mark it as sent first, so two pulls never send it twice
        seen = state.setdefault("status", {})
        for tid, rec in state["tickets"].items():
            t = get(tid) if tid in known else None
            if t is None:
                continue
            sig = _tasks_sig(t, root)
            if sig == rec.get("sig") or now - rec.get("at", 0) < DEBOUNCE:
                continue
            fin = _claim_result(state, tid, rec["to"]) if _just_finished(rec.get("status"), t) else None
            quiet = _quiet_sig(t)
            if fin is None and quiet == rec.get("quiet"):
                rec.update(sig=sig, status=t.get("status"))  # steps or status only: no full copy (B2)
                continue
            due.append((tid, rec["to"], t, fin, rec.get("status"), sig))
            rec.update(sig=sig, at=now, status=t.get("status"), quiet=quiet)
        # one status per ticket: the whole ticket where it was read (it may be newer than its index row)
        current = [full.get(r["id"], r) for r in all_]
        for t in current:
            tid, prev = t["id"], seen.get(t["id"])
            seen[tid] = t.get("status")
            if t.get("status") not in FINISHED:
                state.get("results", {}).pop(tid, None)  # left Review/Done: the next finish is a new round
                state.get("result_refused", {}).pop(tid, None)
            if tid in state["tickets"] or not _just_finished(prev, t):
                continue
            with contextlib.suppress(Refused, OSError, ValueError):
                if (whole := get(tid)) is not None and (fin := _claim_result(state, tid, "phones")):
                    due.append((tid, "phones", whole, fin, prev, None))
        if not hush:
            due.extend(_retry_results(state, current, waits | {d[0] for d in due if d[3]}, get))

    update_state(root, claim)
    sent = []
    for tid, to, t, finished, before, claimed in due:
        shown = {"checklist": _shown_checklist(t)}
        if finished:
            if hush or (tid in waits and t.get("status") == "review"):
                continue  # its entry stays unsent: _retry_results sends it, with the same id, once allowed
            if _send_result(root, tid, to, t, finished):
                sent.append(tid)
            continue
        try:
            progress = tickets.progress_text(shown)
            relay.send_text(root, to, f"Tasks: {progress}" if progress else NEW_TEXT, tid, "note", view=True)
            sent.append(tid)
        except Refused:  # not sent: undo the claim (also the status, so it is sent again next pull)

            def undo(st, tid=tid, before=before, claimed=claimed):
                # compare and set: only our own claim is undone, never a newer one another pull made meanwhile
                rec = st["tickets"].get(tid)
                if claimed is not None:
                    if rec is None or rec.get("sig") != claimed:
                        return
                    rec.update(sig=None, at=0, quiet=None)  # no debounce for the retry
                    if before is None:
                        rec.pop("status", None)
                    else:
                        rec["status"] = before

            with contextlib.suppress(Refused):
                update_state(root, undo)
    return sent


REVIEWER_FIRST = 3600  # seconds the Reviewer has for a ticket the person does not review themselves


def _review_waits(root: Path, now: float | None = None) -> set[str]:
    """The tickets in Review the phone hears nothing about yet (no "Ready for your review", no question),
    because nothing needs the person now: the Check card does not show on the dashboard either (counts.quiet:
    its pull request is in the merge queue, or its own question comes first), or the person said "I review the
    result: no" and the Reviewer, which is on, has not looked at it in this round (at most REVIEWER_FIRST).
    What cannot be read keeps nothing back."""
    from orch import brake, config, counts, reviewer

    now = time.time() if now is None else now
    ids = [r["id"] for r in ticketindex.rows(root) if r.get("status") == "review"]
    since = load_state(root).get("review_since") or {}
    if set(ids) != set(since):

        def seen(st):
            old = st.get("review_since") or {}
            st["review_since"] = {tid: old.get(tid, now) for tid in ids}

        with contextlib.suppress(Refused, OSError):
            update_state(root, seen)
    if not ids:
        return set()
    try:
        whole = ticketindex.load(root, ids)
        hidden = counts.quiet(root, history.shown_json(root, list(whole.values())))
        waits = set(hidden["queue"]) | set(hidden["folded"])
        if config.reviewer_on(root) and config.reviewer_mode(root) == "accept" and not brake.paused(root):
            looked = reviewer._read_state(root)
            waits |= {
                tid
                for tid, t in whole.items()
                if not tickets.human_review(t)
                and "rev" not in (looked.get(tid) or {})
                and now - since.get(tid, now) < REVIEWER_FIRST
            }
    except (Refused, OSError, ValueError, KeyError, TypeError):
        return set()
    return waits


def _send_result(root: Path, tid: str, to: str, t: dict, rec: dict) -> bool:
    """Send one result entry with its own message id. Sent (or the relay already has it: 409) marks the entry
    sent. A definite refusal drops it, if it is still ours (nonce), so the next pull claims it again. Any
    other failure (timeout, 5xx, OSError, a bug) keeps it unsent: the next pull retries with the same id."""
    from orch import relay

    def settle(st, drop):
        cur = st.get("results", {}).get(tid)
        if not cur or cur.get("nonce") != rec["nonce"]:
            return  # a newer round's entry is never touched
        if drop:
            del st["results"][tid]
            n = st.setdefault("result_refused", {})
            n[tid] = n.get(tid, 0) + 1
            if n[tid] >= RESULT_MAX_CLAIMS:
                logging.getLogger("orch").warning(
                    "result push for %s refused %d times: giving up", tid, n[tid]
                )
            st.setdefault("status", {})[tid] = "open"  # seen as just finished again: claimed next pull
            if tid in st["tickets"]:
                st["tickets"][tid].update(sig=None, at=0, status="open")
        else:
            cur["sent"] = True

    ok = drop = False
    try:
        relay.send_text(
            root, to, result_text(t, phone_results.value_hider(root)), tid, "result", mid=rec["mid"]
        )
        ok = True
    except Refused as e:
        if getattr(e, "status", None) == 409:
            ok = True  # the relay has this message id already
        else:
            drop = _definite_refusal(e)
    except Exception:  # noqa: BLE001 - kept for retry, never lost
        pass
    if ok or drop:
        with contextlib.suppress(Refused, OSError):
            update_state(root, lambda st: settle(st, drop))
    return ok


def sync_reviews(root: Path) -> list[str]:
    """fb8: a ticket that enters Review sends the phones ONE review question ("Is this done?", options
    accept / changes, relay.send_review_question); the round (review-<n>) is open while the ticket stays in
    Review. A ticket that leaves Review (dashboard, CLI, an answer) closes its round: the question is stale
    and the next time it enters Review is a new round. Nothing goes out without a paired phone, nor while the
    questions switch is off or in quiet hours (ORCH-5451): no round opens then, so the first pull once it is
    allowed again sends those still in Review. Nor while nothing needs the person yet (_review_waits). Rounds
    are closed at any time. Returns the ticket ids sent."""
    from orch import notify, relay

    phones = _paired(root)
    ask = bool(phones) and notify.questions_allowed(root)
    waits = _review_waits(root) if ask else set()
    due: list[tuple[str, dict, int, str]] = []

    def claim(state):
        # under the lock, as the round state: every ticket's status from the index, only the tickets in
        # Review read in full (ORCH-1622)
        rows = ticketindex.rows(root)
        review_ids = (
            [r["id"] for r in rows if r.get("status") == "review" and r["id"] not in waits] if ask else []
        )
        in_review = ticketindex.load(root, review_ids)
        rv = state.setdefault("reviews", {})
        for r in rows:
            tid, rec = r["id"], rv.get(r["id"])
            t = in_review.get(tid)
            if r.get("status") == "review" and (t is None or t.get("general") is not True):
                if t is not None and ask and not (rec and rec.get("open")):
                    n = int((rec or {}).get("round", 0)) + 1
                    mid = relay.new_id()  # the round is bound to this message: only an answer to it counts
                    rv[tid] = {"round": n, "open": True, "msg": mid}
                    due.append((tid, t, n, mid))
            elif rec and rec.get("open"):
                rec["open"] = False

    update_state(root, claim)
    sent, failed = [], []
    for tid, t, n, mid in due:
        try:
            relay.send_review_question(root, t, n, mid)
            sent.append(tid)
        except (
            Refused,
            OSError,
        ):  # not sent: the round is burned (review-n is never used twice), next pull retries
            failed.append((tid, n, mid))

    def undo(
        st,
    ):  # one write for every round not sent (ORCH-1622: one per ticket was slow with the relay away)
        for tid, n, mid in failed:
            rec = st.get("reviews", {}).get(tid)
            if rec and rec.get("round") == n and rec.get("msg") == mid:
                rec["open"] = False

    if failed:
        with contextlib.suppress(Refused):
            update_state(root, undo)
    return sent


CARD_TRIES = 3  # a card the relay keeps refusing is given up after this many sends (the plain question stays)


def _passing_fault(e: Exception) -> bool:
    """A send that failed because the relay was away or busy (no answer, 429, 502-504), not because it
    refused the card: such a try does not count towards CARD_TRIES, or three pulls during a short relay
    fault would keep the card from the phones for good."""
    if not isinstance(e, Refused):
        return True  # OSError: the network or a file hiccup
    if not hasattr(e, "status"):
        return False  # orch's own refusal (held back): the same at every try
    if e.status is None:
        return not getattr(e, "blocked", False)
    return e.status in (429, 502, 503, 504)


_CARD_NAME = re.compile(
    r"[^./\\\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069\u200e\u200f\u061c]"
    r"[^/\\\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069\u200e\u200f\u061c]{0,254}"
)


def _card_verdicts(root: Path, tid: str, card: dict, shown: dict):
    """(src, name, mime, data, verdict) for every reviewed file of a card, in order, with no side effect: the
    one decision what goes to the phones (_card_files sends by it, card_phone_problems warns by it). data is
    the file as it is sent, with its metadata (ORCH-3998); verdict is ok, held_back (gone,
    changed since it was reviewed, not a sendable type or name, a secret in its name), too_large (over the
    20 files / MAX_PHONE_CARD budget), secret or unknown (the secret check, _scan_verdict with photo_ok)."""
    from orch import review

    count = total = 0
    h = phone_results.value_hider(root)
    for src in review.card_files_of(card):
        name = src.rsplit("/", 1)[-1]
        mime = review.MIMES.get(Path(name).suffix.lower())
        data = review.read_reviewed(root, tid, shown, src)  # None: gone or no longer the reviewed bytes
        if data is None or not data or mime is None or not _CARD_NAME.fullmatch(name):
            yield src, name, mime, data, "held_back"
            continue
        if h is None or not _text_clean(name, h):  # a file name is shown to the person: no secret in it
            yield src, name, mime, data, "held_back"
            continue
        if count >= 20 or total + len(data) > review.MAX_PHONE_CARD:
            yield src, name, mime, data, "too_large"
            continue
        verdict = _scan_verdict(root, data, name, photo_ok=True)
        if verdict == "ok":
            count += 1
            total += len(data)
        yield src, name, mime, data, verdict


_PROBLEM_WORDS = {
    "held_back": "it changed after it was put on the card, or this kind of file does not go to the phone",
    "too_large": "the card's pictures are over the 20 MB the phone takes",
    "unknown": "it can't be checked for passwords; save it as a plain PNG or JPEG screenshot",
    "secret": "it looks like it holds a password or key",
}


def card_phone_problems(root: Path, tid: str, card: dict, shown: dict) -> list[str]:
    """One line per reviewed file of a card that would not reach the phones, with why (orch ask says them at
    once, so the helper can fix the picture before the person looks). Empty without a paired phone."""
    if not _paired(root):
        return []
    return [
        f"{name} will not show on the phone: "
        f"{_mac_why(root, data) if verdict == 'mac' else _PROBLEM_WORDS[verdict]}."
        for _src, name, _mime, data, verdict in _card_verdicts(root, tid, card, shown)
        if verdict != "ok"
    ]


def _card_files(root: Path, tid: str, card: dict, shown: dict, state: dict) -> tuple[dict, list[dict]]:
    """(refs, card_files) for the reviewed files of a card (relay-api.md 'Review cards on the phone'): every
    file goes through the secret check (_scan) and the 20 MB card budget, then is uploaded once (_upload).
    refs maps a stored src to its card_files index, or to "held_back" (not a sendable type or name, changed
    since it was reviewed, a secret) / "too_large" (over the budget): never uploaded, the phone says
    "Open on the computer". Raises Refused when an upload fails (the relay is away: the card is retried)."""
    refs: dict = {}
    files: list[dict] = []
    for src, name, mime, data, verdict in _card_verdicts(root, tid, card, shown):
        if verdict in ("secret", "unknown", "mac"):
            _note_skipped(root, tid, data, name, verdict, state)
        if verdict != "ok":
            refs[src] = "too_large" if verdict == "too_large" else "held_back"
        elif (blob := _upload(root, data, state, strict=True)) is None:
            raise Refused("A card file could not be uploaded.")
        else:
            refs[src] = len(files)
            files.append(
                {
                    "blob_id": blob["blob_id"],
                    "name": name,
                    "size": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                    "mime": mime,
                }
            )
    return refs, files


_CARD_NOT_TEXT = {"kind", "type", "id", "src", "signs"}  # enums, ids and file references: not shown as text


def _text_clean(t: str, h) -> bool:
    """True when a text is a fixed point of the value hider and redact: showing it hides nothing."""
    return h.hide_text(t) == t and redact(t) == t


def wire_card_clean(wire, h) -> bool:
    """Every text of a wire card (title, why, need, then, open, doc, table cells, option texts, alt, note)
    survives the value hider and redact unchanged. A card with a text that would be hidden is not sent."""
    if isinstance(wire, str):
        return _text_clean(wire, h)
    if isinstance(wire, list):
        return all(wire_card_clean(x, h) for x in wire)
    if isinstance(wire, dict):
        return all(wire_card_clean(v, h) for k, v in wire.items() if k not in _CARD_NOT_TEXT)
    return True


def sync_cards(root: Path) -> list[str]:
    """Review stack: every open card question (a question with a stored card) of a ticket goes to the paired
    phones ONCE, as the question with its card, the reviewed files (uploaded through the secret check) and the
    digest the phone echoes (relay.send_question). Nothing goes out without a paired phone, and a question
    already sent to the phones (by `orch ask` or an earlier sync) is not sent again. A card that does not pass
    the wire check goes out without `card` (a plain question). Returns "<ticket>:<question>" sent."""
    from orch import notify, review

    if not _paired(root):
        return []
    if not notify.questions_allowed(root):  # ORCH-4150: off or quiet hours: cards wait, sent once allowed
        return []
    sent: list[str] = []
    for item in review.stack(root):
        if item["key"] == "review":
            continue
        tid, qid = item["ticket"], item["key"]
        key = f"{tid}:{qid}"
        try:
            ticket = tickets.load(root, tid)
            q = next(x for x in ticket["questions"] if x["id"] == qid)
        except (Refused, OSError, ValueError, KeyError, StopIteration):
            continue
        if not isinstance(q.get("card"), dict) or q.get("answer") is not None:
            continue  # a plain question is asked with `orch ask`
        if _send_card(root, ticket, q):
            sent.append(key)
    return sent


# another workspace asks to have work done here, or an answer to one waits for Send
REQUEST_KINDS = ("relay:request", "relay:allow", "relay:answer", "relay:loop", "relay:question")


def sync_requests(root: Path) -> list[str]:
    """ORCH-5815: an open question about another workspace's work (a new request, a task that needs Allow)
    goes to the paired phones ONCE. orch makes it itself, so no `orch ask` sends it. Not sent here: a command
    in the new format (the phone shows its own card) and a group's task (chat_groups asks that itself).
    Off or in quiet hours it waits, and goes once allowed. Returns "<ticket>:<question>" sent."""
    from orch import notify, relay

    if not _paired(root) or not notify.questions_allowed(root):
        return []
    sent: list[str] = []
    for t in ticketindex.load_where(  # only the files of open relay tickets with an open question (ORCH-1622)
        root,
        lambda r: (
            "relay" in (r.get("ext") or ())
            and r.get("questions_open")
            and r.get("status") not in tickets.CLOSED
        ),
    ):
        for q in t.get("questions") or []:
            if q.get("kind") not in REQUEST_KINDS or q.get("answer") is not None or q.get("taken_back"):
                continue
            if q.get("sent_at") or relay.asked_to_phones(root, t["id"], q["id"]) or _own_card(root, q):
                continue
            if _send_request(root, t, q):
                sent.append(f"{t['id']}:{q['id']}")
    return sent


def _own_card(root: Path, q: dict) -> bool:
    """The phones get this Allow another way: a v2 command's card, or a group's allow question."""
    from orch import commands, relay

    a = q.get("action")
    if q.get("kind") != "relay:allow" or not isinstance(a, dict):
        return False
    if commands.record(root, {"from": a.get("peer"), "id": a.get("message")}) is not None:
        return True
    try:
        return relay.msg_group(relay.load_message(root, str(a.get("message"))))
    except (Refused, OSError, ValueError):
        return False


def _send_request(root: Path, ticket: dict, q: dict) -> bool:
    """One send, claimed first (two readers never send it twice) and given up after CARD_TRIES refusals. A
    relay that cannot be reached is no refusal: the outbox keeps the message."""
    from orch import relay

    key, digest = f"{ticket['id']}:{q['id']}", tickets.question_digest(q)
    claimed: list[bool] = []

    def claim(st):
        rec = st.setdefault("cards", {}).get(key) or {}
        if rec.get("digest") == digest or rec.get("tries", 0) >= CARD_TRIES:
            return
        st["cards"][key] = {"digest": digest, "tries": rec.get("tries", 0) + 1, "done": False}
        claimed.append(True)

    update_state(root, claim)
    if not claimed:
        return False
    try:
        relay.send_question(root, ticket, q)
    except (Refused, OSError) as exc:
        relay.log_send_failure(root, f"the request {key} not sent to the phones", exc)

        def undo(st):
            st["cards"][key]["digest"] = None

        with contextlib.suppress(Refused, OSError):
            update_state(root, undo)
        return False

    def done(st):
        st["cards"][key]["done"] = True

    with contextlib.suppress(Refused, OSError):
        update_state(root, done)
    return True


def send_card_again(root: Path, ticket: dict, q: dict) -> bool:
    """A refused phone answer used up the relay's one answer to this card's message (#2285): the open card
    goes to the phones again as a new message, the same way sync_cards sends it, so a phone that may decide
    can still answer. True when sent."""
    if not _paired(root) or not isinstance(q.get("card"), dict) or q.get("answer") is not None:
        return False
    return _send_card(root, ticket, q, again=True)


def _send_card(root: Path, ticket: dict, q: dict, again: bool = False) -> bool:
    """Send one open card question (sync_cards); `again` sends it even when it went out before."""
    from orch import relay, review

    tid, qid = ticket["id"], q["id"]
    key = f"{tid}:{qid}"
    digest = tickets.question_digest(q)
    if not again and relay.asked_to_phones(root, tid, qid):
        return False
    claimed: list[bool] = []

    def claim(st, key=key, digest=digest, claimed=claimed):
        rec = st.setdefault("cards", {}).get(key)
        if not again and rec and (rec.get("digest") == digest or rec.get("tries", 0) >= CARD_TRIES):
            return  # sent (a changed card is re-sent later, M4) or given up
        st["cards"][key] = {"digest": digest, "tries": (rec or {}).get("tries", 0) + 1, "done": False}
        claimed.append(True)

    update_state(root, claim)
    if not claimed:
        return False
    state = load_state(root)
    try:
        refs, files = _card_files(root, tid, q["card"], q.get("shown") or {}, state)
        h = phone_results.value_hider(root)
        if h is None or not wire_card_clean([q["text"], q["options"]], h):
            raise Refused("held back: the question text would be hidden or cannot be checked")
        try:
            wire: dict | None = review.wire_card(q["card"], refs)
            if not wire_card_clean(wire, h):
                wire = None  # a card text with a key or value in it: the question goes without the card
        except Refused:
            wire = None  # the contract: send the question without the card
        if wire is None:
            files = []
        # the pictures the person sees on the computer but not on the phone (the Review page says it)
        missing = sum(1 for v in refs.values() if not isinstance(v, int)) if wire is not None else len(refs)
        relay.send_question(
            root,
            ticket,
            q,
            card=wire,
            card_files=files or None,
            digest=digest if wire else None,
            phone_missing=missing,
        )
    except (Refused, OSError) as e:
        passing = _passing_fault(e)

        def undo(st, key=key, digest=digest, passing=passing):
            rec = st.get("cards", {}).get(key)
            if rec and rec.get("digest") == digest and not rec.get("done"):
                rec["digest"] = None  # retried at the next pull (up to CARD_TRIES)
                if passing:  # the relay was away or busy: that is not the relay refusing this card
                    rec["tries"] = max(0, rec.get("tries", 1) - 1)

        with contextlib.suppress(Refused):
            update_state(root, undo)
        return False
    finally:

        def merge(st, state=state):
            st["blobs"].update(state["blobs"])
            if state.get("secret_skipped") is not None:
                st["secret_skipped"] = state["secret_skipped"]

        with contextlib.suppress(Refused, OSError):
            update_state(root, merge)

    def done(st, key=key):
        st["cards"][key]["done"] = True

    with contextlib.suppress(Refused, OSError):
        update_state(root, done)
    return True


def close_rounds(root: Path, tid: str) -> None:
    """The ticket left Review: its open review round is stale at once (called by tickets.apply_op under the
    ticket lock, before the new status is written). Reads first: without phones nothing is written."""
    rec = load_state(root).get("reviews", {}).get(tid)
    if not (isinstance(rec, dict) and rec.get("open")):
        return

    def op(st):
        r = st.get("reviews", {}).get(tid)
        if r:
            r["open"] = False

    update_state(root, op)


def close_review(root: Path, tid: str, n, msg_id) -> bool:
    """Close review round n of a ticket (compare and set), only for an answer to the round's own question
    message. True only for the call that closed it: the one answer that may act. A closed, older, unknown
    or other-message round is False."""
    won = []

    def op(st):
        rec = st.get("reviews", {}).get(tid)
        if rec and rec.get("open") and rec.get("round") == n and msg_id and rec.get("msg") == msg_id:
            rec["open"] = False
            won.append(True)

    update_state(root, op)
    return bool(won)


def reopen_review(root: Path, tid: str, n, msg_id) -> None:
    def op(st):
        rec = st.get("reviews", {}).get(tid)
        if rec and rec.get("round") == n and rec.get("msg") == msg_id:
            rec["open"] = True

    update_state(root, op)


NEW_TEXT = "Ticket on your workspace"
OPEN_MAX = 100  # open tickets the phone gets a light row for (newest first; ORCH-3541: titles first)
DONE_HOURS = 24  # a finished ticket stays on the phone this long


def _is_recent(ticket: dict, now: float) -> bool:
    if ticket.get("status") not in ("done", "dropped"):
        return True
    try:
        at = datetime.fromisoformat(str(ticket.get("updated_at"))).timestamp()
    except ValueError:
        return False
    return now - at <= DONE_HOURS * 3600


def sync_open(root: Path, now: float | None = None) -> list[str]:
    """Every open ticket (and a done one for 24 h) gets a chat on every paired phone: one quiet note with
    the snapshot (kind note, never pushed), at most OPEN_MAX, newest first, once per ticket and phone.
    It goes to the phone's own address: a note to "phones" is only shown to phones that were paired when
    it was sent, so a phone paired later would never see the old tickets. Returns the ticket ids sent."""
    from orch import relay

    now = time.time() if now is None else now
    phones = [
        p["id"] for p in relay._read_dir(root).get("phones", []) if str(p.get("id", "")).startswith("ph_")
    ]
    if not phones:
        return []
    state = load_state(root)
    done_for = state.setdefault("synced", {})
    # the newest open tickets from the index rows; only the ones a phone has no chat for yet are read in full
    rows = [r for r in ticketindex.rows(root) if _is_recent(r, now)]
    rows.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    newest = [r["id"] for r in rows[:OPEN_MAX]]
    whole = ticketindex.load(
        root, [tid for tid in newest if any(tid not in set(done_for.get(ph, [])) for ph in phones)]
    )
    open_ = [whole[tid] for tid in newest if tid in whole]
    sent: list[str] = []
    for ph in phones:
        have = set(done_for.get(ph, []))
        for t in [t for t in open_ if t["id"] not in have]:
            progress = tickets.progress_text({"checklist": _shown_checklist(t)})
            text = f"Tasks: {progress}" if progress else NEW_TEXT
            try:
                view = light_view(root, t)
            except Refused:
                continue  # ORCH-3993: a stored value in its text: only this ticket waits, not older ones
            try:
                # ORCH-3541 (B1): titles first. The phone gets the light row; the full page and its files
                # come when the person opens the ticket there (body.load, sync_loads).
                relay.send_text(root, ph, text, t["id"], "note", view=view)
            except Refused:
                break  # the relay is away or refuses this phone: the next pull tries again
            have.add(t["id"])

            running = _light_run(root, t)

            def mark(st, ph=ph, t=t, running=running):
                _listed_now(st, t, ph, time.time(), running)

            update_state(root, mark)
            if t["id"] not in sent:
                sent.append(t["id"])
    return sent
