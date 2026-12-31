"""The secrets that only the name of their field gives away (ORCH-6565), for the one check of what leaves or
is saved (secretscan.refuse_if_secret_in)."""

from __future__ import annotations

import re

from orch import secretscan

# `next_page_token`: where the next page of a list starts, no secret. The whole name: SYNC_TOKEN is one
_PAGING_NAME = re.compile(
    r"(?i)(?:next|prev|previous)?[_.-]?(?:page|cursor|continuation)[_.-]?token|next[_.-]?sync[_.-]?token"
)


_COUNT = re.compile(r"\d{1,4}|\d{1,3}(?:[.,']\d{3}){1,4}")  # `tokens: "5200"`, "1,250,000"


def named(doc, path: str = "", name: str = "", top: bool = True):
    """(field, "label: line") for every line of text under a field whose name only ever holds a secret
    (password, client_secret), however deep: such a value is often known by its name alone (ORCH-6565). Under
    a password name a number and a plain word count too; under any other name they say something else
    (`tokens: 5200`, `token: missing`)."""
    if isinstance(doc, dict):
        for k, v in doc.items():
            if (
                top
                and k in secretscan._ALLOW_FIELDS
                and isinstance(v, str)
                and secretscan._ALLOW_TOKEN.fullmatch(v)
            ):
                continue
            k = str(k)
            strong = secretscan._strong_name(k) and _PAGING_NAME.fullmatch(k) is None
            yield from named(v, f"{path}.{k}" if path else k, k if strong else name, False)
    elif isinstance(doc, (list, tuple)):
        for i, v in enumerate(doc, 1):
            yield from named(v, f"{path}[{i}]" if len(doc) > 1 else path, name, False)
    elif name and type(doc) in (int, str):
        password = secretscan._password_name(name)
        if type(doc) is int and not password:
            return
        # a label every rule knows, not the raw name (`password for admin`), and before each line: a line is
        # judged by what stands on it
        counts = name.lower().endswith("tokens")
        for line in map(str.strip, str(doc).splitlines()):
            if line and (password or not (secretscan._word_text(line) or counts and _COUNT.fullmatch(line))):
                yield path, f"{'password' if password else 'token'}: {line}"
