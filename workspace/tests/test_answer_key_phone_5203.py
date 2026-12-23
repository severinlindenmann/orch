"""ORCH-5203: which saved phone answer is rewritten once its key is kept (the whole path from a phone is in
test_onesend.py). Key values are built at run time."""

from orch import keepkey

KEY = "sk-ant-" + "oat01-hXcAF5KQxgYUNzxtdje0KeKAF" + "BMYuQ7gJ79yy99aPv3GpIK"


def test_the_older_answer_shape_and_only_the_answer_on_the_ticket_is_rewritten():
    def msg(text):
        return {"type": "answer", "body": {"question_id": "q1", "answer": text}}

    def cut(text, kept):
        got = keepkey.without_answer_key(msg(text), kept, str.strip)
        return got and got["body"]["answer"]

    assert cut(f"{KEY} thanks", "[key api-key] thanks") == "[key api-key] thanks"
    assert cut(f"replace [key old] with {KEY}", "replace [key old] with [key api-key]") == (
        "replace [key old] with [key api-key]"
    )
    assert cut(f"{KEY} thanks", f"{KEY} thanks") is None  # the key could not be kept: never lost
    other = KEY[:-4] + "Zz9q"
    assert cut(f"a later one {other}", "[key api-key] thanks") is None  # not applied: stays as sent
