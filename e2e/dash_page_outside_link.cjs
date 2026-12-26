// ORCH-4923: a click on an outside link in a ticket's web page opens it in a new tab. Real dashboard web files in
// Chromium; the page and its policy come from ticketfiles.py itself (read by python3), every request answered in memory.
// usage: [PW_DIR=..] node --test e2e/dash_page_outside_link.cjs
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {execFileSync} = require('node:child_process');
const headless = require('./headless.cjs'); // the keychain options (ORCH-615)

const PW = process.env.PW_DIR || path.join(os.homedir(), 'orch-dev', 'e2e', 'dashboard', 'node_modules');
const DASH = path.join(__dirname, '..', 'workspace-addons', 'dashboard');
const WEB = path.join(DASH, 'src', 'orch_dashboard', 'web');
const FIX = path.join(DASH, 'tests', 'fixtures', 'state-chat-settings.json');
const KIT = path.join(__dirname, '..', 'workspace', 'src', 'orch_ui', 'static');
const BASE = 'http://dash.test';
const OUT = 'https://outside.test/';
const TYPES = {'.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.png': 'image/png', '.json': 'application/json'};
const PAGE = 'links.html';
const HTML = `<!doctype html><body><p><a id="plain" href="${OUT}plain">plain link</a></p><button id="self" onclick="window.open('${OUT}self')">opens by itself</button><div id="later"></div>
<script>document.getElementById('later').innerHTML = '<a id="made" href="${OUT}made">made by the page</a>'</script></body>`;

// The page as the dashboard serves it: its body and policy from ticketfiles.py.
function served() {
  // the three constants are plain literals: read from the source, so any python3 will do
  const py = 'import ast,json,sys\n'
    + 'v={n.targets[0].id:ast.literal_eval(n.value) for n in ast.parse(open(sys.argv[1],encoding="utf-8").read()).body'
    + ' if isinstance(n,ast.Assign) and getattr(n.targets[0],"id","") in ("PAGE_CSP","PAGE_ESC","PAGE_LINKS")}\n'
    + 'print(json.dumps({"csp":v["PAGE_CSP"],"add":(v["PAGE_ESC"]+v["PAGE_LINKS"]).decode()}))';
  const out = JSON.parse(execFileSync('python3', ['-c', py, path.join(DASH, 'src', 'orch_dashboard', 'ticketfiles.py')], {encoding: 'utf8'}));
  return {csp: out.csp, body: HTML.replace('</body>', () => out.add + '</body>')};
}

test('outside links in a ticket page open in a new tab', {timeout: 120_000}, async () => {
  const {chromium} = require(path.join(PW, 'playwright'));
  const base = JSON.parse(fs.readFileSync(FIX, 'utf8'));
  delete base._note; delete base.chat_activity; delete base.act_answer;
  const file = {type: 'file', ref: `.orch/tickets/t_page01/evidence/${PAGE}`, source: `.orch/tickets/t_page01/artifacts/${PAGE}`, text: '1 KB', summary: 'Links', by: 'agent:claude', at: '2026-12-11T08:24:06Z'};
  const ticket = {id: 't_page01', key: 'PIL-91', title: 'A page with links', status: 'review', created_at: '2026-12-10T07:00:00Z', updated_at: '2026-12-11T08:30:00Z',
    checklist: [{id: 'c1', text: 'Make the page', done: true, evidence: [file]}], children: [], parent: null, questions: [], refs: [], history: [], summary: 'Page added.'};
  const page_ = served();
  const browser = await headless.launch(chromium);
  try {
    const context = await browser.newContext({viewport: {width: 1280, height: 900}});
    await context.route('**/*', async route => {
      const url = new URL(route.request().url());
      const json = body => route.fulfill({status: 200, contentType: 'application/json', body: JSON.stringify(body)});
      if (url.href.startsWith(OUT)) return route.fulfill({status: 200, contentType: 'text/html', body: '<h1>Outside</h1>'});
      if (url.origin !== BASE) return route.abort();
      if (url.pathname === '/api/state') return json({...base, rev: 'r1', tickets: [ticket, ...base.tickets]});
      if (url.pathname === '/api/artifacts/t_page01') return json({files: [{name: PAGE, size: 1000, mtime: '2026-12-11T08:24:02Z'}]});
      if (url.pathname.startsWith('/view/')) return route.fulfill({status: 200, contentType: 'text/html', headers: {'Content-Security-Policy': page_.csp}, body: page_.body});
      if (url.pathname === '/api/events') return route.fulfill({status: 204, body: ''});
      if (url.pathname.startsWith('/api/')) return route.fulfill({status: 404, body: ''});
      const rel = url.pathname === '/' ? 'index.html' : path.normalize(url.pathname).replace(/^[/\\]+/, '');
      const kit = rel.startsWith('kit' + path.sep);
      const f = kit ? path.join(KIT, rel.slice(4)) : path.join(WEB, rel);
      if (!f.startsWith(kit ? KIT : WEB) || !fs.existsSync(f)) return route.fulfill({status: 404, body: ''});
      return route.fulfill({status: 200, contentType: TYPES[path.extname(f)] || 'application/octet-stream',
        headers: {'Content-Security-Policy': "default-src 'self'; img-src 'self' data:; style-src 'self'; frame-src 'self'"}, body: fs.readFileSync(f)});
    });
    const page = await context.newPage();
    await page.goto(BASE + '/#ticket/t_page01');
    await page.waitForSelector('iframe.preview-live', {timeout: 15_000});
    const frame = page.frameLocator('iframe.preview-live');
    for (const [id, to] of [['#plain', 'plain'], ['#made', 'made']]) {
      const [tab] = await Promise.all([context.waitForEvent('page', {timeout: 10_000}), frame.locator(id).click()]);
      await tab.waitForLoadState();
      assert.equal(tab.url(), OUT + to);
      assert.equal(await tab.evaluate(() => window.opener), null, 'no handle on the dashboard');
      await tab.close();
    }
    // what the page may not do: open a tab without a click, open one itself, or open the dashboard or a script address
    const opened = []; context.on('page', p => opened.push(p.url()));
    const inner = page.frames().find(f => f.url().includes('/view/'));
    // (evaluate itself counts as a click for 5 s, so the frame sends later, by itself)
    await inner.evaluate(to => { setTimeout(() => parent.postMessage({orchOpenLink: to}, '*'), 6000); }, OUT + 'no-click');
    await page.waitForTimeout(6500);
    await frame.locator('#self').click();
    for (const to of [BASE + '/#home', '/api/state', 'javascript:alert(1)']) {
      await frame.locator('#plain').evaluate((a, to) => a.onclick = e => { e.preventDefault(); parent.postMessage({orchOpenLink: to}, '*'); }, to);
      await frame.locator('#plain').click();
    }
    await page.waitForTimeout(800);
    assert.deepEqual(opened, []);
    assert.equal(await frame.locator('#plain').count(), 1, 'the ticket page stays in its frame');
  } finally {
    await browser.close();
  }
});
