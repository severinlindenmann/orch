"""ORCH-6679: the page of another computer said "No helper works on this computer now.". The real helpers card of
web/monitor.js runs in node."""

import json
import re
import shutil
import subprocess
from importlib import resources

import pytest

RUNNER = r"""
const h = (tag, props, ...kids) => [(props || {}).text || '', ...kids].flat(9).filter(x => typeof x === 'string' && x).join('|');
const helpersCard = eval('(' + process.argv[1] + ')');
process.stdout.write(JSON.stringify(helpersCard({rows: [], meta: '', other: null}, process.argv[2])));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
@pytest.mark.parametrize(
    ("name", "says"),
    [("", "No helper works on this computer now."), ("Büro Mac", "No helper works on Büro Mac now.")],
)
def test_the_empty_card_names_its_computer(name, says):
    page = resources.files("orch_monitor").joinpath("web", "monitor.js").read_text(encoding="utf-8")
    card = re.search(r"function helpersCard\(.*?\n  }", page, re.DOTALL).group()
    out = subprocess.run(
        ["node", "-e", RUNNER, card, name],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout).split("|")[-1] == says
