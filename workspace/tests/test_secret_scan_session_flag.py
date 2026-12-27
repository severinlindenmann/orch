"""ORCH-6396: "session" is also an ordinary word, so a plain word after it is prose."""

import pytest

from orch import phone_view, secretscan

S = "--" + "session"  # written in parts: the scan reads this file too


@pytest.mark.parametrize(
    "line",
    [
        f"start the browser with {S} flag",
        f"the {S} flag reads as a secret",
        f"pass {S} then the id",
        f"add the --no-{S[2:]}-persistence flag, then start",
        f"the --resume-{S[2:]} flag.",
        f"{S}s list",
        f"{S} name",
        f"use {S}-id then",
        f"with {S}\tflag",
        f"the {S}   flag\nand more",
    ],
)
def test_a_plain_word_after_a_session_flag_passes(line):
    assert secretscan.find(line, shape=True) == []
    assert secretscan.find(line) == []
    assert phone_view._scrub_text(line) == line


@pytest.mark.parametrize(
    "line",
    [
        f"run {S} k7Qd93mZp2 now",
        f"run {S} Sunshine now",
        f"run {S} abc-def-ghi now",
        f"run {S} qzxkvbnmtr now",
        f'run {S} "flag" now',
        f"run {S}=flag now",
        f"run {S}-token flag now",
        f"run {S}-secret flag now",
        f"run {S}-id a1B2c3D4e5 now",
        f"run {S} abcdefghijklmnopqrs",
        "run --token flag now",
        "run --password flag now",
    ],
)
def test_a_value_after_a_session_flag_and_other_flags_still_count(line):
    assert secretscan.find(line)
