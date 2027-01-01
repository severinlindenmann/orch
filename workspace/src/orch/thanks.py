"""ORCH-4720: is a message from another workspace only a thank-you? Then it starts no helper.

Strict on purpose: a real request must never be taken for a thank-you. The WHOLE text has to be made of the
fixed phrases below and at least one of them has to be a thanks; one other word, a question mark or a link and
the message goes to a helper as before. A program decides, no model.
"""

from __future__ import annotations

import re
import unicodedata

MAX = 240  # a longer text is never only a thank-you

_FOR = (
    r"(?: for (?:the|your|all the) (?:quick |fast |great |good )?"
    r"(?:help|work|update|answer|reply|info|information|message|note|files?|feedback|support|confirmation|result))"
    r"|(?: für (?:die|das|den|deine|eure|ihre) (?:schnelle |rasche |gute )?"
    r"(?:hilfe|arbeit|antwort|info|information|nachricht|dateien?|rückmeldung|bestätigung|feedback|update))"
)
_THANKS = re.compile(
    r"(?:ok |okay |great |perfect |super |good |and |und )?"
    r"(?:(?:many |a lot of |big )?thanks|thank you|thx|merci|grazie(?: mille)?|mille grazie"
    r"|danke(?: ?schön)?|(?:vielen|besten|herzlichen|lieben) dank)"
    r"(?: a lot| so much| very much| again| all| vielmals| sehr| nochmals| beaucoup)?"
    rf"(?:{_FOR})?"
)
_POLITE = re.compile(
    r"ok|okay|great|perfect|super|understood|noted|got it"
    r"|(?:all |well |everything )?(?:received|arrived)|(?:alles |gut )?(?:erhalten|angekommen)"
    r"|all good|all clear|alles gut|alles klar|verstanden"
    r"|(?:there is |it needs )?no (?:further |more )?(?:action|reply|answer|response)"
    r" (?:is )?(?:needed|required|necessary)"
    r"|nothing (?:else |more |further )?(?:to do|needed)|keine antwort nötig|nichts (?:weiter |mehr )?zu tun"
    r"|have a (?:nice|good|great) (?:day|evening|weekend)|(?:best|kind) regards|cheers|bye"
    r"|(?:liebe|viele|beste|freundliche) grüsse|schönen (?:tag|abend)"
)
# the phrases that say "it reached me": one of them makes a text of nothing but these phrases an
# acknowledgement. A bare "ok" or "great" is none: it may be a yes
_ACK = re.compile(
    r"understood|noted|got it|(?:all |well |everything )?(?:received|arrived)"
    r"|(?:alles |gut )?(?:erhalten|angekommen)|all good|all clear|alles gut|alles klar|verstanden"
)
_PARTS = re.compile(r"[.!,;:\n]+| [-–—] ")
_GREETING = (
    r"(?:hello|hi|hey|hallo|hoi|sali|grüezi|grüss gott|moin|servus|salut|bonjour|bonsoir"
    r"|buongiorno|ciao|hola|hej|good (?:morning|afternoon|evening|day)|guten (?:morgen|tag|abend))"
)
_HELLO = re.compile(
    rf"{_GREETING}(?: (?:and )?{_GREETING})*(?: there| all| everyone| again| zusammen| zäme| miteinander)?"
)
_SMILEY = re.compile(r"[:;]-?[)(dp]+")


def _phrases(raw: str) -> list[str]:
    """The text cut into its phrases, lower case, for the two "nothing but" checks."""
    raw = raw.lower().replace("ß", "ss").replace("’", "'")
    # emoji and their joiners say nothing to act on; every other character stays and so fails the match below
    raw = "".join(" " if unicodedata.category(c) == "So" else "" if c in "\ufe0f\u200d" else c for c in raw)
    parts = [" ".join(p.split()) for p in _PARTS.split(raw)]
    return [p for p in parts if p]


def only_hello(text) -> bool:
    """ORCH-6430: True when the text greets and says nothing else ("Hello?" too)."""
    raw = unicodedata.normalize("NFC", str(text or ""))
    if len(raw) > MAX:
        return False
    # a smiley, a skin tone, "…" or "~" say no more than the emoji _phrases drops
    raw = _SMILEY.sub(" ", raw.lower())
    raw = "".join("" if unicodedata.category(c) in ("Sk", "Cf") and c != "~" else c for c in raw)
    parts = _phrases(re.sub(r"[?~…]", ".", raw))
    return bool(parts) and all(_HELLO.fullmatch(p) for p in parts)


def only_thanks(text) -> bool:
    """True when the text says thank you and nothing else."""
    raw = unicodedata.normalize("NFC", str(text or ""))
    if len(raw) > MAX or "?" in raw or "¿" in raw:
        return False
    parts = _phrases(raw)
    return any(_THANKS.fullmatch(p) for p in parts) and all(
        _THANKS.fullmatch(p) or _POLITE.fullmatch(p) for p in parts
    )


def only_ack(text) -> bool:
    """True when the text only confirms that something reached them ("Received, all good."). Used where the
    ticket is finished already: anywhere else such a text may be the go-ahead a helper waits for."""
    raw = unicodedata.normalize("NFC", str(text or ""))
    if len(raw) > MAX or "?" in raw or "¿" in raw:
        return False
    parts = _phrases(raw)
    return any(_ACK.fullmatch(p) for p in parts) and all(
        _THANKS.fullmatch(p) or _POLITE.fullmatch(p) for p in parts
    )


_ASKS = re.compile(
    r"\?|\b(?:please|pls|bitte|confirm|bestätig\w*|let (?:me|us) know"
    r"|tell (?:me|us)|gib\w* bescheid|ok to|okay to)\b",
    re.IGNORECASE,
)
# an order without a please: a sentence of ours that starts with what they should do
_ORDER = re.compile(
    r"(?:^|[.!:;\n])\s*(?:[-*]\s*)?(?:(?:now|then|also|so|and)\s+)?(?:send|give|check|reply|answer|share|review|update|make|add"
    r"|do|run|look|read|write|use|fix|test|install|remove|delete|keep|wait|start|stop|set|put|approve|decide"
    r"|schick\w*|send\w*|prüf\w*|mach\w*|antwort\w*|schau\w*|lies|schreib\w*)\b",
    re.IGNORECASE,
)


_NO_REPLY = re.compile(
    r"(?:there is |it needs )?no (?:further |more )?(?:action|reply|answer|response)"
    r" (?:is )?(?:needed|required|necessary)|keine antwort nötig"
)


def no_reply(text) -> bool:
    """Does the text say, as a sentence of its own, that no reply is needed (ORCH-5846)?"""
    raw = unicodedata.normalize("NFC", str(text or "")).lower()
    return any(_NO_REPLY.fullmatch(" ".join(p.split())) for p in _PARTS.split(raw))


def asks(text) -> bool:
    """Does a text of ours ask for something? Then "OK, thanks" may be the answer, and a helper reads it."""
    said = str(text or "")
    return bool(_ASKS.search(said) or _ORDER.search(said))
