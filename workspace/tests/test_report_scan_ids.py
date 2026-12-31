"""ORCH-6875: a report's state files are keyed by ticket and run ids. An id that ends in pw (`t_06f8pw`)
read as a field name made the count under it a password: the report was never sent, and was made again. The
scanner keeps no exemption for ids (ORCH-66); only the report's own id-keyed tables are read without them."""

import json

import pytest

from orch import relay_problems
from orch.errors import Refused

PW = "hunter2" + "xyz"  # a made-up password, built at run time
TID, RID = "t_06f8pw", "r_abc123pw"


def _report(tmp_path, rel: str, doc) -> None:
    f = tmp_path / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(doc), encoding="utf-8")
    (tmp_path / "SUMMARY.md").write_text("# Diagnostic report", encoding="utf-8")
    relay_problems.scan(tmp_path, tmp_path)


@pytest.mark.parametrize(
    "rel,data",
    [
        ("state/queues.json", {"pending_input": {TID: 3, "t_07abpw": 1}}),
        ("state/queues.json", {"pending_record_writes": {RID: 2}}),
        ("state/tickets.json", {"tickets": {TID: {"status": "active", "age_s": 1800}}}),
        ("state/runs.json", {"runs": {TID: {"run": RID, "process": "alive", "pid": 4242}}}),
    ],
)
def test_an_id_that_spells_pw_is_no_password_name(tmp_path, rel, data):
    _report(tmp_path, rel, {"data": data})


@pytest.mark.parametrize(
    "rel,doc",
    [
        # a password under its own name stays refused, also below an id
        ("state/tickets.json", {"data": {"tickets": {TID: {"password": PW}}}}),
        ("state/queues.json", {"data": {"pending_input": {TID: f"password: {PW}"}}}),
        # only an id in an id-keyed table of state/: any other key keeps counting
        ("state/queues.json", {"data": {"pending_input": {"db_pw": PW}}}),
        ("state/queues.json", {"data": {"other": {TID: PW}}}),
        ("state/queues.json", {TID: PW}),
        ("content/ticket.json", {"data": {"tickets": {TID: PW}}}),
    ],
)
def test_a_password_in_a_report_stays_refused(tmp_path, rel, doc):
    with pytest.raises(Refused, match="nothing was sent"):
        _report(tmp_path, rel, doc)


def test_the_table_beside_data_is_read_the_same_way(tmp_path):
    """tickets.json as `diag_collect.collect` writes it: `revision` stands next to `data`."""
    _report(tmp_path, "state/tickets.json", {"data": {"tickets": {TID: {}}}, "revision": {TID: 12}})


def test_no_value_is_lost_beside_an_id(tmp_path):
    rows = {TID: f"password: {PW}", "id-1": 1, "ids": 2}
    with pytest.raises(Refused, match="nothing was sent"):
        _report(tmp_path, "state/queues.json", {"data": {"pending_input": rows}})
