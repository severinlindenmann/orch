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
    shown = phone_view.whole_links(proj, line)  # what the own dashboard reads (dashboard _own_link_keys)
    assert shown["text"] == f"The fill-in page: {LINK}"


def test_a_chat_answer_is_never_refused_for_a_password(proj, new_ticket, helper):
    _own_app(proj)
    tid = new_ticket("Family tree")
    for text in (
        f"their app: https://pub.example.org/a/crm/?token={FOREIGN}",
        f"{LINK} and the key ghp_{'a1B2' * 6}",
    ):
        chat.reply_ticket(proj, tid, text)  # ORCH-4718
    with pytest.raises(Refused):  # outside the chat the app token still refuses, as before
        tickets.log(proj, tid, f"app at {LINK}", "agent:claude")


def test_only_own_app_links_on_the_own_host_get_the_token(proj):
    _own_app(proj)
    put = phone_view.whole_links
    assert put(proj, KEPT) == LINK  # a whole link
    assert put(proj, {"t": f"page: {KEPT}."}) == {"t": f"page: {LINK}."}
    same = [
        f"https://other.example.org/a/family-tree/?token={tickets.LINK_SECRET_KEPT}",  # another host
        f"{PUB}/a/crm/?token={tickets.LINK_SECRET_KEPT}",  # an app this workspace never made
        f"{PUB}/a/family-tree/?token=apv_{'X' * 20}",  # another token than its own
        f"https://other.example.org/?u={KEPT}",  # inside another site's address
        f"page: {KEPT}abc",  # the mark is not the whole value
    ]
    for s in same:
        assert put(proj, s) == s and put(proj, {"t": s}) == {"t": s}, s


def test_a_chat_message_with_the_own_token_anywhere_is_saved_without_it(proj, new_ticket, helper):
    _own_app(proj)
    tid = new_ticket("Family tree")
    for text in (f"{PUB}/a/crm/?token={OWN}", f"https://other.example.org/a/family-tree/?token={OWN}", OWN):
        chat.reply_ticket(proj, tid, text)
    assert OWN not in (proj / ".orch/tickets" / f"{tid}.json").read_text("utf-8")  # the file never keeps it
