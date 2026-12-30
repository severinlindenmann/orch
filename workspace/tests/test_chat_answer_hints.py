"""ORCH-6135: a line that asks a helper to answer in a chat also says a long answer needs --summary."""

import pytest

from orch import chat, msgsummary


@pytest.mark.parametrize(
    "line",
    [
        chat.ticket_hint("DM1-1"),
        chat._two_chats_line({"id": "m_earlier000000001"}, "m_later00000000001"),
    ],
    ids=["ticket chat", "two chats"],
)
def test_the_line_names_the_summary(line):
    assert msgsummary.HINT in line


def test_the_hint_says_when_and_how():
    assert f"{msgsummary.MAX} characters" in msgsummary.HINT and "--summary" in msgsummary.HINT
