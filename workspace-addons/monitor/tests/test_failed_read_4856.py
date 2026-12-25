"""ORCH-4856: when the page's own data does not load, the person reads one plain sentence with Try again: no JSON, no
path, no system error and none of the browser's own words. The real page script and master script run in node."""

import json
import shutil
import subprocess
import threading
import urllib.error
import urllib.request
from importlib import resources

import pytest

from orch_monitor import server

OFFLINE = "orch did not answer. Try again in a moment."
AFTER = " Monitor keeps checking meanwhile."
RUNNER = r"""
const vm = require('node:vm'), fs = require('node:fs');
class N {
  constructor() { this.dataset = {}; this.style = {}; this.hidden = false; this.textContent = ''; }
  setAttribute() {} addEventListener() {} append() {} prepend() {} replaceChildren() {} querySelector() { return null; } querySelectorAll() { return []; }
}
const [page, kit, how, status, body] = process.argv.slice(1);
const ids = {};
const document = {createElement: () => new N(), createElementNS: () => new N(), documentElement: new N(), body: new N(), addEventListener() {},
  getElementById: id => ids[id] || (ids[id] = new N()), querySelector: () => null, querySelectorAll: () => []};
const window = {addEventListener() {}, UI: {}};
window.parent = window;
const ctx = vm.createContext({document, window, Node: N, location: {href: 'http://x/', search: '', hash: '', pathname: '/', origin: 'http://x'},
  history: {replaceState() {}, state: null}, URL, URLSearchParams, addEventListener() {}, crypto: globalThis.crypto,
  matchMedia: () => ({matches: false, addEventListener() {}}), console: {error() {}, log() {}}, setTimeout, clearTimeout, setInterval() {},
  fetch: async () => {
    if (how === 'gone') throw new TypeError('Failed to fetch');
    return {ok: +status < 400, status: +status, text: async () => body, json: async () => JSON.parse(body)};
  }});
vm.runInContext(fs.readFileSync(kit, 'utf8'), ctx);
vm.runInContext(fs.readFileSync(page, 'utf8'), ctx);
setTimeout(() => process.stdout.write(JSON.stringify({text: ids['error-text'].textContent, shown: !ids.error.hidden, loaded: !ids.loaded.hidden})), 30);
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
@pytest.mark.parametrize(
    ("how", "status", "body", "says"),
    [
        ("gone", 0, "", OFFLINE),
        ("answer", 503, '{"error": "[Errno 13] Permission denied: \'/Users/lea/ws/.orch/x.json\'"}', OFFLINE),
        ("answer", 503, "[Errno 13] Permission denied: '/Users/lea/ws/.orch/x.json'", OFFLINE),
        ("answer", 502, "<html><body>Bad gateway</body></html>", OFFLINE),
        ("answer", 200, "<html>not the data</html>", OFFLINE),
        ("answer", 503, '{"error": "The list is busy. Try again."}', "The list is busy. Try again."),
        ("answer", 403, "Open this page from the dashboard.", "Open this page from the dashboard."),
    ],
)
def test_a_failed_read_says_one_plain_sentence(how, status, body, says):
    page = resources.files("orch_monitor").joinpath("web", "monitor.js")
    kit = resources.files("orch_ui").joinpath("static", "widgets.js")
    out = subprocess.run(
        ["node", "-e", RUNNER, str(page), str(kit), how, str(status), body],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == {"text": says + AFTER, "shown": True, "loaded": False}


def test_the_error_card_has_try_again():
    html = resources.files("orch_monitor").joinpath("web", "index.html").read_text(encoding="utf-8")
    card = html[html.index('id="error"') : html.index('id="loaded"')]
    assert OFFLINE in card and 'id="retry"' in card and "Try again</button>" in card


@pytest.mark.parametrize(
    "cause", [PermissionError(13, "Permission denied", "/Users/lea/x.json"), RuntimeError("/Users/lea/x is a link")]
)
def test_the_server_never_sends_the_cause(ws, monkeypatch, capsys, cause):
    def broken(*a, **k):
        raise cause

    monkeypatch.setattr(server, "answer", broken)
    # ORCH-4975: /api/ answers only with the dashboard's word for a signed-in person
    from orch import pagesession

    monkeypatch.setattr(pagesession, "vouch_key", lambda root, create=False: "workspace-vouch-key-" + "k" * 30)
    reader = {pagesession.READ_VOUCH_HEADER: pagesession.read_vouch_key(ws[0])}
    srv = server.make_server(ws[0], 0, nonce="0" * 32)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        port = srv.server_address[1]
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/page", headers=reader)
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req, timeout=5)
        said = e.value.read().decode()
    finally:
        srv.shutdown()
        srv.server_close()
    assert e.value.code == 503 and server.NOT_READ in said
    assert "lea" not in said and "Errno" not in said
    assert "lea" in capsys.readouterr().err  # the cause is in the log
