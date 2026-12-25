"""ORCH-5865: `sorted(rows, key=lambda r: ...)` is a sort argument, no secret (issue 6574). Only that shape
passes; a value after `key` that is no lambda, or a lambda that holds a quoted value, is still refused."""

import pytest

from orch import secretscan

PW = "hunter2" + "xyz"  # a made-up password, built at run time
TOKEN = "Xk29fLq8" + "Zr7Pw3NbQ"  # a made-up random value


@pytest.mark.parametrize(
    "text",
    [
        "rows = sorted(rows, key=lambda r: not self.is_fix(r))",
        "best = max(items, key=lambda x: x.score)",
        'rows.sort(key=lambda t: (t["status"], t.get("name", "")))',
        "rows.sort(key=lambda a, b: a)",
        "sorted(d, key=lambda k: d.get(k) or '')",
    ],
)
def test_a_sort_key_lambda_is_code(text):
    assert secretscan.find(text) == secretscan.find(text, shape=True) == []
    assert secretscan.scan_file(text.encode(), name="notes.txt") == ([], False)


@pytest.mark.parametrize(
    "text",
    [
        f'key=lambda r: "{PW}"',
        f"key=lambda x: x or '{PW}'",
        f"key=lambda r: {TOKEN}",
        f'key=lambda r: r["{TOKEN}"]',
        f"key=lambda{PW}",
        f"key=lambda:{PW}",
        f"key=lambda x: {PW}",
        f'key=lambda r: r["{PW}"]',
        f'key=lambda r: r or ""{PW}""',
        "key=lambda r: r " + "+ r " * 60,
        f'password=lambda x: "{PW}"',
        f'key = "{PW}"',
    ],
)
def test_a_value_behind_the_word_lambda_is_still_refused(text):
    assert secretscan.find(text) != []
    assert secretscan.find(text, shape=True) != []
