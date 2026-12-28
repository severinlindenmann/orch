"""ORCH-6478, #6351: JavaScript that hands a key on (`key: t.key || ''`) was refused as a secret value. A real
value on the same line is still found. Secret-looking values are built at run time."""

import time

import pytest

from orch import secretscan

VALUE = "ab3cd" + "9ef2gh"  # a made-up value: 11 letters and digits


def _text(line: str) -> list[dict]:
    return secretscan.find(line, strict=False, shape=True)


COPIES = [
    """page.locator('[data-key="space-wait"]')""",
    "{id:t.id, key:t.key || '', title:t.title || ''}",
    "{id:t.id, dataKey:t.key || ''}",
    "const key = t => window.DashHelpers?.ticketKey?.(t) || '';",
    "const key = (t) => t.ticketKey ?? null;",
]


@pytest.mark.parametrize("line", COPIES)
def test_a_key_that_is_handed_on_passes_every_rule(line):
    assert not _text(line)
    assert not secretscan.find(line), "orch secret scan reads a text with the strict rule first"
    assert not secretscan.scan_file(line.encode(), None, name="a.js", strict=True)[0]


@pytest.mark.parametrize(
    "line",
    [
        "{id:t.id, key:'" + VALUE + "'}",
        "const key = '" + VALUE + "';",
        "{key:t.key || '', token:'" + VALUE + "'}",  # another name on the line
        "{key:" + "qWzRtPlKjHgFd" + "SxCvBnMqWeRtY" + ".key}",  # a long random run is no name
        "key: " + VALUE + "4kq8",
    ],
)
def test_a_real_value_next_to_it_is_still_found(line):
    assert _text(line) and secretscan.find(line)


def test_a_reference_with_a_real_fallback_stays_a_hit_of_the_strict_rule():
    assert secretscan.find("{key:t.key || '" + VALUE + "'}")


def test_the_place_of_a_hit_skips_the_reference():
    line = "{key:t.key || '', sid:'" + VALUE + "'}"
    hit = secretscan.find(line)[0]
    assert "after the name sid" in secretscan.place(line, hit, shape=False)


def test_a_long_line_stays_fast():
    for line in ("key:a.b" * 8000, "key = (a) => " * 4000):
        start = time.monotonic()
        _text(line)
        assert time.monotonic() - start < 5
