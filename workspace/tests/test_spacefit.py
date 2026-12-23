"""ORCH-4500: `orch ticket new --space auto` puts a new ticket in the one open space it clearly fits (a
program, no AI call), says so in the history, and does nothing when no space is clearly ahead."""

import json

from orch import spacefit

BY = ("--by", "human:tester")


def ok(run, *argv):
    code, out, err = run(*argv, "--json", *BY)
    assert code == 0, err
    return json.loads(out)


def space(run, name, *more):
    return ok(run, "space", "new", name, *more)["space"]


def new(run, title, *more):
    d = ok(run, "ticket", "new", title, *more)
    return d.get("ticket", d)


def seed(run):
    web = space(run, "Website relaunch", "--goal", "New pricing page, contact form and blog")
    sup = space(run, "Customer support", "--goal", "Answer tickets from customers faster")
    hire = space(run, "Hiring 2027", "--goal", "Two engineers and a designer")
    for title, sp in (
        ("Write the pricing page copy", web),
        ("Move the blog to the new site", web),
        ("Reply templates for refunds", sup),
        ("Job ad for the designer", hire),
    ):
        new(run, title, "--space", sp["id"])
    for title in ("Clean up the laptop", "Book the team dinner"):
        new(run, title)
    return web, sup, hire


def test_clear_fit_goes_in_and_says_so(proj, run):
    web, _, _ = seed(run)
    t = new(run, "Fix the broken contact form on the new pricing page", "--space", "auto")
    assert t["space"] == web["id"]
    assert any(h["text"] == "Added to the space Website relaunch by orch" for h in t["history"])


def test_no_clear_fit_stays_out(proj, run):
    seed(run)
    t = new(run, "Order coffee beans", "--space", "auto")
    assert "space" not in t
    assert not any("by orch" in h["text"] for h in t["history"])


def test_close_call_stays_out(proj, run):
    seed(run)
    # pricing (Website relaunch) and customers (Customer support) both match: nobody is twice as good
    t = new(run, "Customers ask about the pricing", "--space", "auto")
    assert "space" not in t


def test_note_counts_too(proj, run):
    _, sup, _ = seed(run)
    t = new(run, "Look at this", "--note", "Customers wait too long for refunds replies", "--space", "auto")
    assert t["space"] == sup["id"]


def test_one_word_of_a_todo_or_a_ticket_title_is_not_enough(proj, run):
    """ORCH-4837: the ticket went into an unrelated space and was gone from the Tickets list."""
    trip = space(run, "School trip", "--goal", "A day out with the kids")
    ok(run, "space", "todo", trip["id"], "Order the food")
    new(run, "Print the forms", "--space", trip["id"])
    for i in range(20):  # a rare word weighs more the more tickets there are
        new(run, f"Chore number{i}")
    assert "space" not in new(run, "Order the cake for Friday", "--space", "auto")
    assert "space" not in new(run, "Print the posters", "--space", "auto")
    # two shared words, or one of the name or goal, still are
    assert new(run, "Order more food", "--space", "auto")["space"] == trip["id"]
    assert new(run, "Pay for the trip", "--space", "auto")["space"] == trip["id"]


def test_finished_space_is_never_picked(proj, run):
    web, _, _ = seed(run)
    ok(run, "space", "finish", web["id"])
    t = new(run, "Fix the broken contact form on the new pricing page", "--space", "auto")
    assert t.get("space") != web["id"]


def test_no_spaces_is_fine(proj, run):
    t = new(run, "Fix the broken contact form", "--space", "auto")
    assert "space" not in t


def test_sub_ticket_keeps_its_parents_space(proj, run):
    web, sup, _ = seed(run)
    parent = new(run, "Support week", "--space", sup["id"])
    kid = new(run, "Pricing page contact form", "--parent", parent["id"], "--space", "auto")
    assert kid["space"] == sup["id"]
    loose = new(run, "Loose parent")
    kid2 = new(run, "Pricing page contact form blog", "--parent", loose["id"], "--space", "auto")
    assert "space" not in kid2


def test_undo_takes_it_out(proj, run):
    web, _, _ = seed(run)
    t = new(run, "Fix the broken contact form on the new pricing page", "--space", "auto")
    ok(run, "space", "remove", web["id"], t["id"])
    shown = ok(run, "ticket", "show", t["id"])
    shown = shown.get("ticket", shown)
    assert "space" not in shown


def test_a_big_space_does_not_win_by_size(proj, run):
    big = space(run, "Everything else")
    for i in range(40):
        new(run, f"Misc chore {i} about invoices laptops printers coffee page form", "--space", big["id"])
    small = space(run, "Website relaunch", "--goal", "Contact form and pricing page")
    t = new(run, "Fix the contact form on the pricing page", "--space", "auto")
    assert t.get("space") == small["id"]


def test_words_drop_short_and_common_ones():
    assert spacefit.words("The new Pricing page, and a form!") == {"pricing", "page", "form"}
    assert spacefit.words("") == set()


def test_a_space_cannot_be_called_auto(proj, run):
    code, _, err = run("space", "new", "Auto", *BY)
    assert code == 2 and "cannot be called auto" in err


def test_one_word_of_a_ticket_title_is_never_enough(proj, run):
    """ORCH-4850: a word gets rarer with every other ticket, so from about 22 open tickets one was enough."""
    sp = space(run, "Marketing")
    new(run, "Fix the zeppelin hangar door", "--space", sp["id"])
    for i in range(30):
        new(run, f"Chore number{i} about topic{i}")
    assert "space" not in new(run, "Order a new hangar", "--space", "auto")
    assert new(run, "Paint the zeppelin hangar", "--space", "auto")["space"] == sp["id"]
