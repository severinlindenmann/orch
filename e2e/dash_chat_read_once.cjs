// ORCH-5723: read marks in Chat. Real dashboard web files in Chromium (own browser, mock keychain), every request
// answered in memory, as the server does: the answer of every action is the state.
// 1. The chat of a ticket with no chat line and no open question (it has no row in the chat list) posted chat.read
//    about five times a second for ever: each answer was a new state, and the open chat marked on every state. The
//    same right after its only question was answered in its chat, where its row also left the list. Now: no post,
//    and the open chat keeps its row.
// 2. Two pages open. The first reads the conversation with another workspace; the second, on Home, kept "Chat 1"
//    until a click. Now the number is gone within 10 seconds, and with no number left the page stops looking.
// usage: [PW_DIR=..] [SHOTS_DIR=..] node --test e2e/dash_chat_read_once.cjs
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const headless = require('./headless.cjs'); // the keychain options (ORCH-615)

const PW = process.env.PW_DIR || path.join(os.homedir(), 'orch-dev', 'e2e', 'dashboard', 'node_modules');
const OUT = process.env.SHOTS_DIR || path.join(os.tmpdir(), 'dash-chat-read-once');
const WEB = path.join(__dirname, '..', 'workspace-addons', 'dashboard', 'src', 'orch_dashboard', 'web');
const FIX = path.join(__dirname, '..', 'workspace-addons', 'dashboard', 'tests', 'fixtures', 'state-chat-settings.json');
const KIT = path.join(__dirname, '..', 'workspace', 'src', 'orch_ui', 'static');
const BASE = 'http://dash.test';
const TYPES = {'.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.png': 'image/png', '.json': 'application/json'};
const QUIET = 't_l6diqq';  // no chat line, no question
const ASKED = 't_xcl5y8';  // one open question, nothing else
const WS = 'ws_abcdefghij';
const WATCH = 10_000;      // the ticket's own measure: 10 seconds

// A browser on the fake workspace. `server` holds what the dashboard would: the state, the chat list rows, the
// conversation with the other workspace; `posts` every action a page sent.
async function open(width) {
  const {chromium} = require(path.join(PW, 'playwright'));
  fs.mkdirSync(OUT, {recursive: true});
  const state = JSON.parse(fs.readFileSync(FIX, 'utf8'));
  delete state._note; delete state.chat_activity; delete state.act_answer;
  const asked = state.tickets.find(t => t.id === ASKED);
  state.chat = {messages: []};
  // `orch chat list`: a row only for a ticket with a chat line or an open question
  state.ticket_chats = [{id: ASKED, key: asked.key, title: asked.title, status: asked.status, last_at: asked.updated_at,
    last: {kind: 'question', text: asked.questions[0].text}, unread: 0, open_questions: 1}];
  const server = {state, rev: 1, unread: 1, posts: []};
  const browser = await headless.launch(chromium);
  const context = await browser.newContext({viewport: {width, height: width === 390 ? 844 : 800}});
  await context.route('**/*', async route => {
    const req = route.request();
    const url = new URL(req.url());
    const json = body => route.fulfill({status: 200, contentType: 'application/json', headers: {'X-Orch-Boot': 'e2eboot01'}, body: JSON.stringify(body)});
    if (url.origin !== BASE) return route.abort();
    if (url.pathname === '/api/state') return json(state);
    if (url.pathname === '/api/chat/contacts') return json([{ws: WS, name: 'Management', can: {chat: true, files: true}, count: 1, unread: server.unread, last_at: '2026-11-11T08:00:00Z'}]);
    if (url.pathname === '/api/chat/thread/' + WS) return json({ws: WS, messages: [{id: 'm_0123456789', by: WS, text: 'Hello, can you check the plant list by Friday?', at: '2026-11-11T08:00:00Z'}]});
    if (url.pathname === '/api/act') {
      const body = req.postDataJSON();
      server.posts.push(body);
      if (body.op === 'chat.read' && body.args.workspace === WS) server.unread = 0;
      if (body.op === 'answer') {  // the core: the question is answered, the ticket has no open question and no chat line
        const t = state.tickets.find(x => x.id === body.args.ticket);
        t.questions = t.questions.map(q => q.id === body.args.question ? {...q, answer: body.args.answer, answered_by: 'human:me', answered_at: '2026-11-11T09:00:00Z'} : q);
        t.status = 'open';
        state.needs = state.needs.filter(n => n.ticket !== t.id);
        state.ticket_chats = state.ticket_chats.filter(r => r.id !== t.id);
      }
      state.rev = 'rev-' + (++server.rev);  // every answer is a new state
      return json(state);
    }
    if (url.pathname === '/api/events') return route.fulfill({status: 204, body: ''});
    if (url.pathname.startsWith('/api/')) return route.fulfill({status: 404, body: ''});
    const rel = url.pathname === '/' ? 'index.html' : path.normalize(url.pathname).replace(/^[/\\]+/, '');
    const kit = rel.startsWith('kit' + path.sep);
    const file = kit ? path.join(KIT, rel.slice(4)) : path.join(WEB, rel);
    if (!file.startsWith(kit ? KIT : WEB) || !fs.existsSync(file)) return route.fulfill({status: 404, body: ''});
    return route.fulfill({status: 200, contentType: TYPES[path.extname(file)] || 'application/octet-stream',
      headers: {'Content-Security-Policy': "default-src 'self'; img-src 'self' data:; style-src 'self'"}, body: fs.readFileSync(file)});
  });
  const errors = [];
  const page = async hash => {
    const p = await context.newPage();
    p.on('pageerror', e => errors.push(String(e)));
    await p.goto(BASE + '/' + hash);
    await p.locator('#content').waitFor();
    await p.waitForTimeout(300);
    return p;
  };
  return {server, browser, context, page, errors};
}
const reads = server => server.posts.filter(p => p.op === 'chat.read');
const rowOf = (page, id) => page.locator(`.chat-list-row[data-id="${id}"]`);

for (const width of [1280, 390]) {
  test(`a ticket with nothing written: its chat sends no read mark and has its row (${width})`, {timeout: 120_000}, async () => {
    const {server, browser, page, errors} = await open(width);
    try {
      const p = await page('#ticket/' + QUIET);
      await p.locator('[data-key="ticket-open-chat"]').first().click();  // the ticket page's "Ticket chat"
      await p.waitForFunction(id => location.hash === '#chat/' + id, QUIET);
      await p.waitForTimeout(WATCH);
      assert.ok(reads(server).length <= 1, `at most one chat.read in 10 seconds, got ${reads(server).length}`);
      assert.equal(await rowOf(p, QUIET).count(), 1, 'the open chat has its row in the list');
      assert.equal(await rowOf(p, QUIET).getAttribute('aria-current'), 'true');
      await p.screenshot({path: path.join(OUT, `quiet-ticket-chat-${width}.png`)});
      assert.deepEqual(errors, []);
    } finally { await browser.close(); }
  });
}

test('the only question answered in its chat: no read marks after it, and the chat keeps its row', {timeout: 120_000}, async () => {
  const {server, browser, page, errors} = await open(1280);
  try {
    const p = await page('#chat/' + ASKED);
    await p.locator('main').getByRole('button', {name: /^Watered/}).first().click();
    await assertSoon(() => server.posts.some(x => x.op === 'answer'), 'the answer was sent');
    const before = reads(server).length;
    await p.waitForTimeout(WATCH);
    assert.ok(reads(server).length - before <= 1, `at most one chat.read in the 10 seconds after the answer, got ${reads(server).length - before}`);
    assert.equal(server.state.ticket_chats.length, 0, 'the core lists the chat no longer');
    assert.equal(await rowOf(p, ASKED).count(), 1, 'the open chat stays in the list');
    await p.screenshot({path: path.join(OUT, 'answered-in-chat-1280.png')});
    assert.deepEqual(errors, []);
  } finally { await browser.close(); }
});

test('two pages: the conversation read on the first takes the Chat number off the second within 10 seconds', {timeout: 120_000}, async () => {
  const {server, browser, page, errors} = await open(1280);
  try {
    const number = p => p.evaluate(() => (document.querySelector('.sidebar a[href="#chat"] .count')?.textContent || '').trim());
    const first = await page('#home'), second = await page('#home');
    let looks = 0;
    second.on('request', r => { if (r.url().endsWith('/api/chat/contacts')) looks += 1; });
    await assertSoon(async () => await number(first) === '1' && await number(second) === '1', 'both pages show Chat 1');
    await first.evaluate(ws => { location.hash = '#chat/' + ws; }, WS);  // the first page opens the conversation
    await assertSoon(() => reads(server).some(x => x.args.workspace === WS), 'the first page marked it read');
    const from = Date.now();
    await assertSoon(async () => await number(second) === '', 'the number on the second page is gone, with no click', WATCH);
    await second.screenshot({path: path.join(OUT, 'second-page-number-gone-1280.png')});
    assert.equal(reads(server).filter(x => x.args.workspace === WS).length, 1, 'read once');
    // nothing unread any more: the second page does not go on looking (one look may still be on its way)
    await second.waitForTimeout(Math.max(0, 6000 - (Date.now() - from)));
    looks = 0;
    await second.waitForTimeout(8000);
    assert.equal(looks, 0, 'no number, no looks');
    assert.deepEqual(errors, []);
  } finally { await browser.close(); }
});

async function assertSoon(fn, what, within = 8000) {
  const end = Date.now() + within;
  for (;;) {
    if (await fn()) return;
    if (Date.now() > end) assert.fail(what + ' (not within ' + within / 1000 + ' s)');
    await new Promise(r => setTimeout(r, 200));
  }
}
