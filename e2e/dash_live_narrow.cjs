// ORCH-6972 (full test 10): four Live panes side by side at 1280 are about 154 px each. A stopped helper's message box
// was a circle of 39 px beside "Continue helper (Opus)", and the box for an own answer under "Why it waits" 25 to 40 px.
// Real dashboard web files in Chromium (own browser, mock keychain), every request answered in memory.
// usage: [PW_DIR=..] [SHOTS_DIR=..] node --test e2e/dash_live_narrow.cjs
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const headless = require('./headless.cjs'); // the keychain options (ORCH-615)

const PW = process.env.PW_DIR || path.join(os.homedir(), 'orch-dev', 'e2e', 'dashboard', 'node_modules');
const OUT = process.env.SHOTS_DIR || path.join(os.tmpdir(), 'dash-live-narrow');
const DASH = path.join(__dirname, '..', 'workspace-addons', 'dashboard');
const WEB = path.join(DASH, 'src', 'orch_dashboard', 'web');
const FIX = path.join(DASH, 'tests', 'fixtures', 'state-chat-settings.json');
const KIT = process.env.KIT_DIR || path.join(__dirname, '..', 'workspace', 'src', 'orch_ui', 'static');  // KIT_DIR: measure an older sheet
const BASE = 'http://dash.test';
const TYPES = {'.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.png': 'image/png', '.json': 'application/json'};
const FOCUS = {name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
  description: 'A live page for one ticket.', page: {path: '/', label: 'Open Focus', live_session: true},
  dashboard: {label: 'Focus', icon: 'target', order: 20}};

function playwright() {
  try { return require(path.join(PW, 'playwright')); } catch (e) { /* the global install */ }
  return require(path.join(require('node:child_process').execFileSync('npm', ['root', '-g'], {encoding: 'utf8'}).trim(), 'playwright'));
}

// Four tickets with a waiting question: two whose helper stopped (the pane keeps its chat and box) and two that never
// had one (the Start choice with "Why it waits").
const IDS = ['t_narrow01', 't_narrow02', 't_narrow03', 't_narrow04'];
const STOPPED = IDS.slice(0, 2);

async function open(browser, {width, height, ids}) {
  const state = JSON.parse(fs.readFileSync(FIX, 'utf8'));
  delete state._note; delete state.chat_activity; delete state.act_answer;
  state.addons.push(FOCUS);
  state.settings.addons.push(FOCUS);
  for (const [i, id] of IDS.entries()) state.tickets.push({id, key: 'PIL-' + (90 + i), title: 'Send the offer ' + (i + 1), status: 'waiting',
    checklist: [], children: [], parent: null, created_at: '2026-11-10T07:00:00Z', updated_at: '2026-11-11T07:00:00Z', model: {name: 'opus'},
    sessions: STOPPED.includes(id) ? [{id: 'conv-' + i, agent: 'claude', last_used: '2026-11-11T07:00:00Z'}] : [],
    questions: [{id: 'q_' + i, text: 'Send the offer now or wait for the new prices?', options: ['Send now', 'Wait'], answer: null}]});
  const sessions = ids.map(id => ({id, key: 'PIL-' + (90 + IDS.indexOf(id)), title: 'Send the offer ' + (IDS.indexOf(id) + 1), running: false, status: 'waiting', word: 'Needs you', agent: 'claude'}));
  const context = await browser.newContext({viewport: {width, height}, colorScheme: 'dark'});
  await context.addInitScript(([width, ids]) => {
    const v = JSON.stringify({mode: 'right', last: 'right', width, panes: ids, tree: {d: 'row', k: ids, z: ids.map(() => 1 / ids.length)}, cur: ids[0]});
    try { localStorage.setItem('orch.live.layer', v); for (const ws of ['Pilatus', 'pilatus']) localStorage.setItem('orch.live.layer.' + ws, v); } catch (e) { /* none */ }
  }, [615, ids]);
  await context.route('**/*', async route => {
    const url = new URL(route.request().url());
    const json = body => route.fulfill({status: 200, contentType: 'application/json', body: JSON.stringify(body)});
    if (url.origin !== BASE) return route.abort();
    if (url.pathname === '/api/state') return json(state);
    if (url.pathname === '/api/sessions') return json({sessions, lines: 8, age_ms: 0});
    if (url.pathname === '/api/events') return route.fulfill({status: 204, body: ''});
    if (url.pathname.startsWith('/api/')) return route.fulfill({status: 404, body: ''});
    const rel = url.pathname === '/' ? 'index.html' : path.normalize(url.pathname).replace(/^[/\\]+/, '');
    const kit = rel.startsWith('kit' + path.sep);
    const file = kit ? path.join(KIT, rel.slice(4)) : path.join(WEB, rel);
    if (!file.startsWith(kit ? KIT : WEB) || !fs.existsSync(file)) return route.fulfill({status: 404, body: ''});
    return route.fulfill({status: 200, contentType: TYPES[path.extname(file)] || 'application/octet-stream', body: fs.readFileSync(file)});
  });
  const page = await context.newPage();
  const errors = []; page.on('pageerror', e => errors.push(String(e)));
  await page.goto(BASE + '/#tickets');
  await page.waitForSelector('#live-dock .live-pane', {timeout: 20000});
  return {context, page, errors};
}

const widths = (page, selector) => page.$$eval(selector, els => els.filter(e => e.offsetParent).map(e => Math.round(e.getBoundingClientRect().width)));

for (const [n, width] of [[4, 1280], [3, 1280], [4, 1920]]) {
  test(`${n} panes side by side at ${width}: every box is wide enough to write in`, {timeout: 120_000}, async () => {
    fs.mkdirSync(OUT, {recursive: true});
    const browser = await headless.launch(playwright().chromium);
    try {
      const {page, errors} = await open(browser, {width, height: 800, ids: IDS.slice(0, n)});
      await page.waitForSelector('[data-live-msg$=":stopped"] textarea', {timeout: 20000});
      await page.waitForSelector('[data-key="start-why-text"]', {timeout: 20000});
      await page.screenshot({path: path.join(OUT, `live-narrow-${n}-${width}.png`)});
      const panes = await widths(page, '#live-dock .live-pane');
      const box = await widths(page, '[data-live-msg$=":stopped"] textarea');
      const answer = await widths(page, '[data-key="start-why-text"]');
      console.log(JSON.stringify({n, panes, box, answer}));
      assert.equal(box.length, 2); assert.equal(answer.length, n - 2);
      assert.ok(Math.min(...box) >= 100, `message boxes: ${box} px in panes of ${panes} px`);
      assert.ok(Math.min(...answer) >= 90, `answer boxes: ${answer} px in panes of ${panes} px`);
      assert.deepEqual(errors, []);
    } finally { await browser.close(); }
  });
}
