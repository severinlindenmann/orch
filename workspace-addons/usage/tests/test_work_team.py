"""The Work part's By person: everyone together, and the tickets that cost most."""

from orch_usage import team

ROWS = [
    {"owner": "human:anna", "finished": 5, "open": 3, "seconds": 8 * 3600 + 600, "cost": 24.1},
    {"owner": "", "finished": 4, "open": 2, "seconds": 59, "cost": 17.7},
    {"owner": "agent:claude", "finished": 0, "open": 1, "seconds": 0, "cost": 0},
    "bad row",
]


def usage(**changes):
    return {"schema": "orch.usage/1", "days": 30, "seconds": 1, "team": ROWS, "tickets": [], **changes}


def test_people_and_everyone():
    v = team.build(usage())
    assert v["people"] == [
        {"name": "anna", "finished": 5, "open": 3, "time": "8 h 10 min", "cost": "$24.10"},
        {"name": "No owner", "finished": 4, "open": 2, "time": "1 min", "cost": "$17.70"},
        {"name": "A helper", "finished": 0, "open": 1, "time": "–", "cost": "–"},  # never "$0.00"
    ]
    assert v["everyone"] == {
        "name": "Everyone",
        "finished": 9,
        "open": 6,
        "time": "8 h 11 min",
        "cost": "$41.80",
    }


def test_tickets_without_owner_count_for_the_chosen_person():
    """ORCH-410: 'You: Anna' is chosen: one row under that name, not 'No owner'."""
    people = team.build(usage(), "anna")["people"]
    assert [(p["name"], p["finished"], p["cost"]) for p in people] == [
        ("anna", 9, "$41.80"),
        ("A helper", 0, "–"),
    ]


def test_cost_most_is_three_tickets_by_money():
    tickets = [
        {"id": f"t_{n}", "key": f"ORCH-{n}", "title": f"T{n}", "total": 9 - n, "cost": n * 1.5}
        for n in range(5)
    ]
    got = team.build(usage(tickets=[*tickets, {"id": "t_x", "cost": "9"}, None]))["tickets"]
    assert [(t["key"], t["cost"]) for t in got] == [
        ("ORCH-4", "$6.00"),
        ("ORCH-3", "$4.50"),
        ("ORCH-2", "$3.00"),
    ]
    assert got[0]["id"] == "t_4" and team.build(usage(tickets=tickets[:1]))["tickets"] == []


def test_an_unreadable_answer_is_an_error_never_zeros():
    for bad in (None, [], {"schema": "other/1"}, {"schema": "orch.usage/1"}):
        assert team.build(bad) == {"error": team.ERROR}
    assert (
        team.build(usage(team=[{"owner": "human:a", "cost": "41.8", "seconds": "x"}]))["people"][0]["cost"]
        == "–"
    )
