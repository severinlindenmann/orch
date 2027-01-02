"""ORCH-7056: words a person spoke say so wherever a helper reads them. Speech to text gets some words wrong,
and a helper that takes a transcript for typed text trips over a word nobody said. One line, the same
everywhere (the dashboard's livevoice.js and the kit's composer.js write it under words spoken into a box)."""

from __future__ import annotations

NOTE = "(Voice transcript: some words may be misheard.)"


def of(body: dict) -> str:
    """The transcript of a message that was spoken, "" when it was typed (typed words win)."""
    voice = body.get("voice")
    if not isinstance(voice, dict) or str(body.get("text") or "").strip():
        return ""
    return str(voice.get("transcript") or "")


def words(body: dict) -> str:
    """What a message says, for a helper: the typed text as it is, a transcript with the line under it."""
    said = of(body)
    return noted(said) if said.strip() else str(body.get("text") or "")


def noted(said: str) -> str:
    """Spoken words with the line under them, once."""
    said = said.rstrip()
    return said if said.endswith(NOTE) else f"{said}\n\n{NOTE}"
