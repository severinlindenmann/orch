"""Places in orch's own code (`cli_secret:_scan`), which the secret check (secretscan.py) reads as no
value."""

from __future__ import annotations

import functools
import re
from pathlib import Path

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


def code_place(name: str, t: str, start: int) -> re.Match[str] | None:
    """`cli_secret:_scan`, `secretscan:refuse_if_secret:241`: a place in orch's own code, as its logs name
    it (ORCH-6745). Only a function orch really has in that module, written right after the colon. None too
    when a value may follow: the function's name is a label itself (`runtoken:ticket_key: <value>`), or one
    of the next three words looks like a value (`cli_secret:_scan <value>`)."""
    from orch import phone_view, secretscan  # secretscan uses this file

    module = name.removeprefix("orch.").removesuffix(".py")
    if t[start - 1 : start] != ":" or module not in _own_modules():
        return None
    m = _PLACE_VALUE.match(t, start)
    if m is None or m.group(1) not in _defined_in(module):
        return None
    if phone_view.secret_name(m.group(1)) and _PLACE_LABEL.match(t, m.end()) is not None:
        return None
    after = t[m.end() :].split(None, 4)[:4]  # the first may be only the place's closing marks
    if any(secretscan._random_piece(w) or secretscan._value_word(w.strip("`'\"()[],.;:*=")) for w in after):
        return None
    return m
