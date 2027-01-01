// ORCH-5235: Settings > Computers, "In a customer's network". Nothing of it before the add-on is on and a customer was
// added; then a second customer from the page, the two codes, one ticket's reach and its commands, the end of it, a new
// ok, a new code and the removal; each step stays after a reload. The customer's computer is the add-on's real program
// with a stand-in sandbox, played by a Python snippet against the stand-in relay (server.py).
const fs = require('node:fs');
const path = require('node:path');

const COMPUTER = `
import json, sys, urllib.parse, urllib.request
from pathlib import Path
root, home, url, token, what, *rest = sys.argv[1:]
root = Path(root)
sys.path.insert(0, rest.pop())
from orch.errors import Refused
from orch_reach import computer, link, wire
from orch_reach import workspace as ws
from reachkit import Box

def http(path, method, body, device=''):
    r = urllib.request.Request(url + path + ('&' if '?' in path else '?') + 'device=' + device, body or None, method=method,
        headers={'X-Orch-Workspace': ${JSON.stringify('WS')}, 'Authorization': 'Bearer ' + token})
    try:
        with urllib.request.urlopen(r, timeout=30) as a:
            return a.read()
    except urllib.error.HTTPError as e:
        x = Refused(e.read().decode()); x.status = e.code
        raise x from None

link.Relay.raw = lambda self, method, path, body=b'', timeout=45, most=0: http(path, method, body, self.device)
c = computer.Computer(Path(home), engine=Box(exit=2 if what == 'fails' else 0), shared=lambda: None)
way = lambda: link.Relay.of(c)
if what == 'join':
    link.net.call_json = lambda m, u, h, b, t: (201, json.loads(http(u.removeprefix(url), m, json.dumps(b).encode())))
    link.join(c, url, rest[0], 'werk-pc-2')
elif what == 'check':
    said, w = [], way()
    real = w.call
    def call(method, p, body=None, timeout=45):
        if 'requests' in p:
            ws.collect(root)
        return real(method, p, body, timeout)
    w.call = call
    def code_a(_):
        ws.collect(root)
        return ws.waiting_code(ws.load(root))[1]
    link.check(c, w, code_a, said.append)
    print(said[-1].split('\\n')[0].removeprefix('Code B: '))
elif what == 'on':
    c.set_addresses(['db.intern:5432'])
    c.set_until(wire.today(c.clock() + 30 * wire.DAY_MS).isoformat())
    (c.folder / 'system').mkdir(exist_ok=True)
    c.turn_on()
    link.keep_up(c, way())
elif what == 'off':
    c.turn_off()
    link.keep_up(c, way())
elif what in ('command', 'fails'):
    ws.run(root, rest[0], 'r_4f8a2c', rest[1], [rest[2]])
    s = link.Service(c, way(), lambda _: None)
    s.stop.set()
    s.once(0)
    for t in s._work.values():
        t.join(10)
    ws.collect(root)
`;

module.exports = {
  name: 'Settings Computers: a computer in a customer’s network, from the ok to its removal',
  covers: ['reach.add', 'reach.check', 'reach.allow', 'reach.end', 'reach.ok', 'reach.code', 'reach.remove'],
  async run({ page, open, reload, act, must, orch, orchAsPerson, python, workspace, home, standins, until, addonOn, addonOff, shot }) {
    const r = standins.relay, k = key => page.locator(`[data-key="${key}"]`), dlg = page.locator('dialog[open]');
    const tests = path.resolve(__dirname, '../../../network-reach/tests');
    const there = (what, ...rest) => python(COMPUTER.replace('"WS"', JSON.stringify(r.workspace)), workspace, path.join(home, 'customer-pc'), r.url, r.token, what, ...rest, tests);
    const day = n => { const d = new Date(Date.now() + n * 864e5); return d.toISOString().slice(0, 10); };
    const letter = path.join(home, 'ok von Muster für uns.pdf');
    fs.writeFileSync(letter, 'We agree.');
    const words = async key => (await k(key).innerText()).replace(/\s+/g, ' ');
    const says = async (key, re) => {
      for (const end = Date.now() + 45000; ; await page.waitForTimeout(500)) {
        const text = await k(key).count() ? await words(key) : '(not there)';
        if (re.test(text)) return;
        if (Date.now() > end) throw new Error(`${key} never said ${re}, but: ${text.slice(0, 600)}`);
      }
    };

    // before: the page names no customer network, with the add-on off
    await open('#settings/computers');
    await k('spare-add').waitFor();
    must(!/customer/i.test(await k('settings-root').innerText()), 'the page names customers although network reach is off');
    orchAsPerson('addon', 'add', 'relay', '--yes');
    if (!fs.existsSync(path.join(workspace, '.orch', 'secrets', 'relay.json'))) orchAsPerson('relay', 'connect', r.url, '--workspace', r.workspace, '--token', r.token);
    await addonOn('network-reach');
    await until(s => (s.settings?.addons || []).some(a => a.name === 'network-reach' && a.active), 'network reach turned on');
    const asked = page.waitForResponse(x => new URL(x.url()).pathname === '/api/reach');
    await reload();
    must((await asked).ok(), 'the list of customers could not be read');
    await k('spare-add').waitFor();
    await says('reach-none', /No customer computer yet.*Add customer computer/);
    await shot('none', k('reach-list'));

    // the first customer and the second, both from this page (ORCH-6705)
    const add = async (name, from, given, until, addresses) => {
      await k('reach-add').click();
      await dlg.getByLabel('Customer', { exact: true }).fill(name);
      await dlg.getByLabel('Written ok').setInputFiles(letter);
      await dlg.getByLabel('Who gave it').fill(from);
      await dlg.getByLabel('Given on').fill(given);
      await dlg.getByLabel('Last day').fill(until);
      await dlg.getByLabel('Addresses it names').fill(addresses);
      await act('reach.add', () => dlg.getByRole('button', { name: 'Add customer' }).click());
      await k('reach-join').waitFor();
    };
    await add('Nordhaus GmbH', 'Jan Peters', day(-3), day(90), 'files.nord.lan:445');
    await dlg.getByRole('button', { name: 'Close' }).click();
    await says('reach-Nordhaus GmbH', /Not connected yet.*New code/);
    await add('Muster AG', 'Petra Keller', day(-1), day(200), 'db.intern:5432\nwiki.intern:443');
    const lines = await k('reach-join').innerText();
    there('join', lines.match(/orch-reach join \S+ (\S+)/)[1]);
    await dlg.getByRole('button', { name: 'Close' }).click();

    // the two codes
    await says('reach-Muster AG', /Codes not compared/);
    const theirs = there('check').trim();
    await says('reach-Muster AG', /Read this code out by phone: \d{3} \d{3}/);
    await k('reach-check-Muster AG').click();
    await dlg.getByLabel('Their code').fill(theirs);
    await act('reach.check', () => dlg.getByRole('button', { name: 'Compare' }).click());
    there('on');
    await reload();
    await says('reach-Muster AG', /On answered.*No ticket.*db\.intern:5432, wiki\.intern:443.*werk-pc-2/);

    // one ticket, its commands, and one nobody answers
    const tid = JSON.parse(orch('ticket', 'new', 'Check the stock export', '--json')).id;
    await reload();
    await k('reach-allow-Muster AG').click();
    await dlg.locator('select[name="ticket"]').selectOption(tid);
    await shot('allow');
    await act('reach.allow', () => dlg.getByRole('button', { name: 'Allow', exact: true }).click());
    await says('reach-Muster AG', /Check the stock export.*Allowed by.*Another ticket/);
    must(!/Allowed by unknown/.test(await words('reach-Muster AG')), 'the allow does not say who gave it');
    there('command', tid, 'psql -h db.intern -c "select count(*) from stock"', 'db.intern:5432');
    there('command', tid, 'curl https://wiki.intern/', 'wiki.intern:443');
    there('fails', tid, 'cat /archive/none.csv', 'db.intern:5432');
    python(['import sys', 'from pathlib import Path', 'from orch_reach import workspace as ws', 'root = Path(sys.argv[1])',
      'rid = ws.run(root, sys.argv[2], "r_4f8a2c", "ls /archive/2026", ["db.intern:5432"])',
      'with ws._state(root) as st:', '    st["requests"][rid]["open_until_ms"] = 1', 'ws.collect(root)'].join('\n'), workspace, tid);
    await reload();
    await says('reach-Muster AG', /Allowed for .*Check the stock export.*Allowed by/);
    await says('reach-Muster AG', /ls \/archive\/2026.*it is not known whether it ran No answer/);
    await says('reach-Muster AG', /curl.*not on the customer’s list Refused.*select count.* Done/);
    await says('reach-Muster AG', /none\.csv.*it ended with an error Failed/);  // ORCH-6916
    must(!await page.getByRole('button', { name: /try again|run again/i }).count(), 'the page offers to send a command again');
    await shot('allowed', k('reach-Muster AG'));
    await act('reach.end', () => k('reach-end-' + tid).click());
    await reload();
    await says('reach-Muster AG', /Allowed for No ticket/);

    // the customer's letter, and a new one
    const [file] = await Promise.all([page.waitForEvent('download'), k('reach-file-Muster AG').click()]);
    must(file.suggestedFilename() === path.basename(letter) && fs.readFileSync(await file.path(), 'utf8') === 'We agree.', 'the ok did not come back as it was given');
    python('import sys; from pathlib import Path; from orch_reach import workspace as ws; ws.taken_back(Path(sys.argv[1]), "Muster AG")', workspace);
    await reload();
    await says('reach-Muster AG', /Ok taken back.*Nothing runs there any more/);
    await k('reach-ok-Muster AG').click();
    await dlg.getByLabel('Written ok').setInputFiles(letter);
    await dlg.getByLabel('Given on').fill(day(0));
    await dlg.getByLabel('Last day').fill(day(300));
    await act('reach.ok', () => dlg.getByRole('button', { name: 'Add the new ok' }).click());
    there('off');
    await reload();
    await says('reach-Muster AG', /Switched off by the customer, since/);

    // a new code for the computer that never joined, then both go
    await act('reach.code', () => k('reach-code-Nordhaus GmbH').click());
    await dlg.getByRole('button', { name: 'Close' }).click();
    for (const name of ['Nordhaus GmbH', 'Muster AG']) {
      await k('reach-remove-' + name).click();
      await act('reach.remove', () => dlg.getByRole('button', { name: 'Remove' }).click());
      await k('reach-' + name).waitFor({ state: 'detached', timeout: 45000 });
    }
    await reload();
    await k('spare-add').waitFor();
    await says('reach-none', /No customer computer yet/);
    await addonOff('network-reach');
    await addonOff('relay');
  },
};
