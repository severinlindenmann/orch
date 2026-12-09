"""ORCH-3593 (owner): a helper may write the whole link of an app THIS workspace made (`?token=apv_…`) in a
ticket chat. The message is saved instead of refused, the ticket file keeps the link without its token (R5.2),
and the person's own dashboard shows the whole link again so it opens. Every other secret still refuses."""

import json

import pytest

from orch import chat, phone_view, tickets
from orch.errors import Refused

PUB = "https://publish.example.org"
OWN = "apv_" + "Zq3" * 7 + "x"  # the shape publish gives an app's view link
FOREIGN = "apv_" + "Hh7" * 7 + "y"  # another workspace's app token: never stored here
LINK = f"{PUB}/a/family-tree/?token={OWN}"
KEPT = f"{PUB}/a/family-tree/?token={tickets.LINK_SECRET_KEPT}"


@pytest.fixture
def helper(monkeypatch):
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("ORCH_RUN", "r_helper0001")


def _own_app(proj):
    sec = proj / ".orch/secrets"
    (sec / "apps").mkdir(parents=True, exist_ok=True)
    (sec / "apps/view-tokens.json").write_text(json.dumps({"family-tree": OWN}), "utf-8")
    (sec / "publish.json").write_text(json.dumps({"url": PUB}), "utf-8")


def test_a_helpers_chat_answer_with_its_own_app_link_is_saved_and_shown_whole(proj, new_ticket, helper):
    _own_app(proj)
    tid = new_ticket("Family tree")
    chat.reply_ticket(proj, tid, f"The fill-in page: {LINK}", f"Page ready: {LINK}")
    text = (proj / ".orch/tickets" / f"{tid}.json").read_text("utf-8")
    assert OWN not in text and KEPT in text  # the ticket keeps the address, never the token
    line = tickets.load(proj, tid)["history"][-1]
    shown = phone_view.with_own_link_keys(proj, line, in_text=True)  # what the own dashboard reads
    assert shown["text"] == f"The fill-in page: {LINK}"


def test_other_secrets_in_a_chat_answer_still_refuse(proj, new_ticket, helper):
    _own_app(proj)
    tid = new_ticket("Family tree")
    for text in (
        f"their app: https://pub.example.org/a/crm/?token={FOREIGN}",
        f"{LINK} and the key ghp_{'a1B2' * 6}",
    ):
        with pytest.raises(Refused):
            chat.reply_ticket(proj, tid, text)
    with pytest.raises(Refused):  # outside the chat the app token still refuses, as before
        tickets.log(proj, tid, f"app at {LINK}", "agent:claude")


def test_only_own_kept_app_links_on_the_own_host_get_the_token(proj):
    _own_app(proj)
    put = phone_view.with_own_link_keys
    assert put(proj, KEPT) == LINK  # a whole link
    assert put(proj, {"t": f"page: {KEPT}."}, in_text=True) == {"t": f"page: {LINK}."}
    assert put(proj, {"t": f"page: {KEPT}"}) == {"t": f"page: {KEPT}"}  # in text only with in_text
    same = [
        f"https://other.example.org/a/family-tree/?token={tickets.LINK_SECRET_KEPT}",  # another host
        f"{PUB}/a/crm/?token={tickets.LINK_SECRET_KEPT}",  # an app this workspace never made
        f"{PUB}/a/family-tree/?token=apv_{'X' * 20}",  # not a kept link
        f"https://other.example.org/?u={KEPT}",  # inside another site's address
        f"page: {KEPT}abc",  # the mark is not the whole value
    ]
    for s in same:
        assert put(proj, s) == s and put(proj, {"t": s}, in_text=True) == {"t": s}, s
