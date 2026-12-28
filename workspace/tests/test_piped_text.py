"""Piped text on Windows (ORCH-6570): Python reads a pipe there in the computer's code page, while Git Bash, a helper
and the dashboard send UTF-8, so an umlaut was kept as two wrong letters. orch reads its input as UTF-8 everywhere."""

import io

import pytest

from orch import cli


def _pipe(monkeypatch, data: bytes):
    """stdin as Windows gives it: a pipe whose text layer has the code page."""
    pipe = io.TextIOWrapper(io.BytesIO(data), encoding="cp1252")
    monkeypatch.setattr("sys.stdin", pipe)
    return pipe


@pytest.mark.parametrize("text", ["Grüße aus Zürich", "東京 – ok"])
def test_piped_text_is_read_as_utf8_whatever_the_code_page(monkeypatch, capsys, text):
    pipe = _pipe(monkeypatch, text.encode("utf-8"))
    with pytest.raises(SystemExit):
        cli.main(["--version"])
    assert pipe.read() == text
