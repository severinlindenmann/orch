"""ORCH-6565: a secret that only the name of its field gives away ({"password": "hunter2xyz"}) is not sent;
ordinary texts and counts under any field, and the relay's own message examples, still are."""

import json
from pathlib import Path

import pytest

from orch import secretfields, secretscan
from orch.errors import Refused

PW = "hunter2" + "xyz"  # a made-up password, built at run time
EXAMPLES = Path(__file__).resolve().parents[2] / "contracts" / "examples"


@pytest.mark.parametrize(
    "body",
    [
        {"password": PW},
        {"text": "Here it is", "login": {"user": "anna", "client_secret": PW}},
        {"data": [{"apiKey": PW}, {"n": 1}]},
        {"password": {"value": PW}},
        {"password": ["none", PW]},
        {"password": 48213377},
        # what the automatic security review of this change found
        {"SYNC_TOKEN": PW},
        {"restart_token": PW},
        {"start_token": PW},
        {"password": "\n\n" + PW},
        {"api_key": "see the line below\n" + PW},
        {"password for admin": PW},
        {"Password (prod)": PW},
        {"secrets": "48213377"},
        {"secrets": ["482133", "918273"]},
        {"tokens": "48213377"},
    ],
)
def test_a_value_known_by_its_field_name_is_not_sent(body):
    with pytest.raises(Refused, match="nothing was sent") as e:
        secretscan.refuse_if_secret_in(None, body)
    assert PW not in str(e.value) and "48213377" not in str(e.value)


def test_the_refusal_names_the_field():
    with pytest.raises(Refused, match="its client_secret"):
        secretscan.refuse_if_secret_in(None, {"login": {"client_secret": PW}})


@pytest.mark.parametrize(
    "body",
    [
        {"text": "Please send me the password by phone, not here."},
        {"password": "Ask Anna for it"},
        {"password": ""},
        {"password": "<your password>"},
        {"password": None, "has_password": True},
        {"tokens": 5200, "max_tokens": 4096, "usage": {"tokens": "5200"}, "total_tokens": "1,250,000"},
        {"next_page_token": "Xk29fLq8" + "Zr7Pw3NbQ", "nextSyncToken": "Xk29fLq8" + "Zr7Pw3NbQ"},
        {"api_key": "read from the vault\nand never written down"},
        {"summary": "The new key for the door is under the mat", "title": "Secret santa"},
        {"secret": "none", "token": "missing", "api_key": "not set", "private_key": "see ticket ORCH-12"},
        {"token": "ora_" + "A" * 22},
        {"sessions": "12", "key": "ORCH-6565"},
    ],
)
def test_ordinary_texts_and_counts_are_sent(body):
    secretscan.refuse_if_secret_in(None, body)


def test_no_message_example_is_refused_for_a_field_name(monkeypatch):
    def said():
        out = {}
        for f in sorted((EXAMPLES / "message").rglob("*.json")):
            doc = json.loads(f.read_text(encoding="utf-8"))
            try:
                secretscan.refuse_if_secret_in(None, doc.get("body", doc) if isinstance(doc, dict) else doc)
            except Refused as e:
                out[f.name] = str(e)
        return out

    now = said()
    monkeypatch.setattr(secretfields, "named", lambda doc: ())
    assert now == said()
