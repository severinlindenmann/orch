// ORCH-3734 (UX audit 10 Dec, finding 3): the page's More below pill (master UI.moreBelow page mode) lay on Tickets rows,
// table headers and add-on pages, and showed on Factory where nothing follows the empty card. Click-through of the real
// dashboard web files in Chromium (own browser, mock keychain), every request answered in memory, the Live bar on (a
// live add-on with no session), at 1280x800, 1920x1080 and 390x844:
//   - Factory (an add-on page in its frame, no ideas yet): no pill.
//   - Tickets (the shared fake workspace, rows below the window): the pill either stays away or lies on nothing of the
//     page: no button, link, field, row, header, picture or words under any part of it.
//   - Tickets with three tickets (nothing below): no pill.
// usage: [PW_DIR=<node_modules holding playwright>] [SHOTS_DIR=<folder>] node --test e2e/dash_more_below.cjs
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const headless = require('./headless.cjs'); // the keychain options (ORCH-615)

const PW = process.env.PW_DIR || path.join(os.homedir(), 'orch-dev', 'e2e', 'dashboard', 'node_modules');
const OUT = process.env.SHOTS_DIR || '';
const ROOT = path.join(__dirname, '..');
const WEB = path.join(ROOT, 'workspace-addons', 'dashboard', 'src', 'orch_dashboard', 'web');
const FACTORY = path.join(ROOT, 'workspace-addons', 'factory', 'src', 'orch_factory', 'web');
const KIT = path.join(ROOT, 'workspace', 'src', 'orch_ui', 'static');
const FIX = path.join(ROOT, 'workspace-addons', 'dashboard', 'tests', 'fixtures', 'state-chat-settings.json');
const BASE = 'http://dash.test';
const TYPES = {'.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.png': 'image/png', '.json': 'application/json'};
const SIZES = [[1280, 800], [1920, 1080], [390, 844]];

function makeState(few) {
  const s = JSON.parse(fs.readFileSync(FIX, 'utf8'));
  delete s._note; delete s.chat_activity; delete s.act_answer;
  if (few) {
    s.tickets = s.tickets.filter(t => !(t.questions || []).some(q => q.answer == null)).slice(0, 3);
    s.needs = [];
  }
  // Factory as a shipped add-on page, and the live add-on so the Live bar is drawn at the foot of the window
  s.addons = [...(s.addons || []).filter(a => !['factory', 'focus'].includes(a.name)),
    {name: 'factory', shipped: true, page: {label: 'Factory'}, dashboard: {label: 'Factory'}},
    {name: 'focus', shipped: true, page: {live_session: true, label: 'Live'}, dashboard: {label: 'Live'}}];
  return s;
}

async function openContext(browser, state, size) {
  const context = await browser.newContext({viewport: {width: size[0], height: size[1]}});
  await context.route('**/*', async route => {
    const url = new URL(route.request().url());
    const json = body => route.fulfill({status: 200, contentType: 'application/json', body: JSON.stringify(body)});
    if (url.origin !== BASE) return route.abort();
    const p = url.pathname;
    if (p === '/api/state' || p === '/api/act') return json(state);
    if (p === '/api/events') return route.fulfill({status: 204, body: ''});
    if (p === '/api/frame-pass') return json({pass: 'p'.repeat(24), file: 'f'.repeat(24), life: 900});
    if (p.endsWith('/api/sessions')) return json({sessions: [], groups: []});
    if (p === '/addon/factory/api/home') return json({orders: [], drafts: [], ideas: [], generated_at: '1'});
    if (p.startsWith('/api/') || p.includes('/api/')) return route.fulfill({status: 404, body: '{}'});
    let root = WEB, rel = p === '/' ? 'index.html' : p.replace(/^\/+/, '');
    if (rel.startsWith('kit/')) { rel = rel.slice(4); root = KIT; }
    else if (rel.startsWith('addon/factory/')) {
      rel = rel.slice('addon/factory/'.length) || 'index.html';
      if (rel.startsWith('kit/')) { rel = rel.slice(4); root = KIT; } else { rel = rel.replace(/^web\//, ''); root = FACTORY; }
    }
    const file = path.normalize(path.join(root, rel));
    if (!file.startsWith(root) || !fs.existsSync(file) || fs.statSync(file).isDirectory()) return route.fulfill({status: 404, body: ''});
    let body = fs.readFileSync(file);
    if (root === FACTORY && rel === 'index.html') body = body.toString().replaceAll('__P__', '/addon/factory');
    return route.fulfill({status: 200, contentType: TYPES[path.extname(file)] || 'application/octet-stream', body});
  });
  return context;
}

// Runs in the page: the pill's box (null when it is left out) and everything of the page under it. The pill is made
// invisible for the look under it, then shown again.
function under() {
  const pill = document.querySelector('.more-below.more-page');
  if (!pill || pill.hidden || !pill.getClientRects().length) return null;
  const r = pill.getBoundingClientRect(), hit = [];
  const BUSY = 'a[href],button,input,select,textarea,summary,[role=button],[role=link],[role=tab],tr,th,thead,[role=row],[role=columnheader],li,h1,h2,h3,h4,h5,h6,img,svg,canvas,iframe,progress,label';
  const range = document.createRange();
  pill.style.visibility = 'hidden';
  try {
    for (let x = r.left + 1; x <= r.right - 1; x += 4) for (let y = r.top + 1; y <= r.bottom - 1; y += 4) {
      const e = document.elementFromPoint(x, y);
      if (!e) continue;
      const c = e.closest(BUSY);
      const name = n => n.tagName.toLowerCase() + (n.id ? '#' + n.id : '') + (n.className && typeof n.className === 'string' ? '.' + n.className.trim().split(/\s+/).join('.') : '');
      if (c) { hit.push(name(c)); continue; }
      for (const n of e.childNodes) {
        if (n.nodeType !== 3 || !n.data.trim()) continue;
        range.selectNodeContents(n);
        if ([...range.getClientRects()].some(q => x >= q.left && x <= q.right && y >= q.top && y <= q.bottom)) hit.push('words "' + n.data.trim().slice(0, 30) + '"');
      }
    }
  } finally { pill.style.visibility = ''; }
  return {box: [r.left, r.top, r.right, r.bottom].map(Math.round), hit: [...new Set(hit)]};
}

const settle = page => page.evaluate(() => new Promise(r => setTimeout(() => requestAnimationFrame(() => requestAnimationFrame(r)), 300)));

let browser;
test.before(async () => { browser = await headless.launch(require(path.join(PW, 'playwright')).chromium); });
test.after(async () => { await browser?.close(); });

for (const size of SIZES) {
  const name = size.join('x');
  test(`${name}: Factory with nothing below shows no More below`, {timeout: 60_000}, async () => {
    const context = await openContext(browser, makeState(false), size), page = await context.newPage();
    try {
      await page.goto(BASE + '/#addon/factory');
      await page.waitForSelector('iframe.embed:not(.embed-loading)', {timeout: 20_000});
      await page.waitForFunction(() => document.body.dataset.liveBar === '1', null, {timeout: 20_000});
      await settle(page);
      const frame = page.frames().find(f => f.url().includes('/addon/factory/'));
      assert.ok(frame, 'the Factory page is in its frame');
      await frame.waitForFunction(() => /No ideas yet/i.test(document.body.innerText), null, {timeout: 20_000});
      await settle(page);
      if (OUT) await page.screenshot({path: path.join(OUT, `more-below-factory-${size[0]}.png`)});
      assert.equal(await page.evaluate(under), null, 'no More below pill on Factory');
    } finally { await context.close(); }
  });

  test(`${name}: Tickets, the pill lies on no row, header, button or words`, {timeout: 60_000}, async () => {
    const context = await openContext(browser, makeState(false), size), page = await context.newPage();
    try {
      await page.goto(BASE + '/#tickets');
      await page.waitForFunction(() => [...document.querySelectorAll('main a[href^="#ticket/"]')].filter(e => e.getClientRects().length).length > 3, null, {timeout: 20_000});
      await page.waitForFunction(() => document.body.dataset.liveBar === '1', null, {timeout: 20_000});
      await settle(page);
      if (OUT) await page.screenshot({path: path.join(OUT, `more-below-tickets-${size[0]}.png`)});
      const goesOn = await page.evaluate(() => document.scrollingElement.scrollHeight > innerHeight + 100);
      assert.ok(goesOn, 'the fake workspace goes on below the window');
      const u = await page.evaluate(under);
      assert.deepEqual(u ? u.hit : [], [], `the pill at ${u && u.box} lies on ${u && u.hit.join(', ')}`);
    } finally { await context.close(); }
  });

  test(`${name}: Tickets with nothing below shows no More below`, {timeout: 60_000}, async () => {
    const context = await openContext(browser, makeState(true), size), page = await context.newPage();
    try {
      await page.goto(BASE + '/#tickets');
      await page.waitForFunction(() => [...document.querySelectorAll('main a[href^="#ticket/"]')].filter(e => e.getClientRects().length).length > 0, null, {timeout: 20_000});
      await page.waitForFunction(() => document.body.dataset.liveBar === '1', null, {timeout: 20_000});
      await settle(page);
      if (OUT) await page.screenshot({path: path.join(OUT, `more-below-tickets-few-${size[0]}.png`)});
      const fits = await page.evaluate(() => {
        const lb = document.querySelector('.lbar')?.getBoundingClientRect().top ?? innerHeight;
        const rows = [...document.querySelectorAll('main a[href^="#ticket/"]')].filter(e => e.getClientRects().length);
        return rows.every(e => e.getBoundingClientRect().bottom <= lb);
      });
      if (!fits) return;  // at this size three tickets do not fit above the Live bar: nothing to check here
      assert.equal(await page.evaluate(under), null, 'no More below pill when every ticket shows');
    } finally { await context.close(); }
  });
}
