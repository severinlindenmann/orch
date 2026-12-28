"""ORCH-6586: only the owner can renew the helper. Everybody else reads who to ask, not a Renew that would refuse."""

import json
import shutil
import subprocess
from importlib import resources

import pytest

RUN = r"""
const vm = require('node:vm'), js = require('node:fs').readFileSync(process.argv[1], 'utf8');
const part = js.slice(js.indexOf('  const looksOnly = '), js.indexOf('  function overview(m)'));
const dataset = {};
const h = (tag, p, ...kids) => ({tag, text: p && p.text, kids: kids.flat().filter(Boolean)});
const all = n => [n, ...n.kids.flatMap(all)];
const c = vm.createContext({h, embedded: true, document: {documentElement: {dataset}}});
vm.runInContext(part + '\nthis.box = oneBox;', c);
const see = words => all(c.box({kind: 'helper', tone: 'error', text: 'Your helper cannot be reached.', button: {do: 'sign-in', words}}))
  .filter(n => n.text).map(n => n.tag + ':' + n.text);
const owner = see('Renew');
dataset.notOwner = '';
process.stdout.write(JSON.stringify([owner, see('Renew'), see('Sign in')]));
"""


def test_who_may_not_renew_reads_who_can():
    node = shutil.which("node")
    if not node:
        pytest.skip("no node here")
    page = resources.files("orch_usage").joinpath("web", "usage.js")
    out = subprocess.run(
        [node, "-e", RUN, str(page)],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    assert out.returncode == 0, out.stderr
    why = "p:Your helper cannot be reached."
    assert json.loads(out.stdout) == [
        [why, "a:Renew"],
        [why, "span:Ask the owner to sign in again."],
        [why, "span:Ask the owner to sign in."],
    ]
