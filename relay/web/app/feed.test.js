// The one feed's folding (feed.js itself, ORCH-5602): the contract's own cases for the state of an item
// (contracts/vectors/message-standard-fanout-v1.json `fold`) and a ticket page from full and light updates in any order.
// Then what the page draws from it: whose line a ticket chat line is (ORCH-5459) and the number on the app icon (ORCH-5462).
// Run: node --test relay/web/app/feed.test.js (relay/tests/browser-page/run.sh runs it in CI).
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
const R = require('./rules.js');
const VEC = require(path.join(__dirname, '../../../contracts/vectors/message-standard-fanout-v1.json'));

// feed.js is one part of the page's script (relay/src/api.rs app_js): it gets here what the other parts give it.
const SRC = fs.readFileSync(path.join(__dirname, 'feed.js'), 'utf8');
const feed = () => new Function('R', 'DEV', 'D', SRC + '\nreturn { F, feedTake, mergeV2Tickets, itemState, stateLabel, lastStop, v2Of, v2Open };')(R, { id: 'ph_me00000001' }, { ws: [], tickets: [] });

const WS = 'ws_orchdev001', ITEM = 'm_00000000000000q1';
test('the contract has fold cases', () => assert.ok(VEC.fold.length >= 7));
for (const c of VEC.fold) {
  test('fold: ' + c.name, () => {
    const p = feed();
    c.events.forEach(({ relay, ...state }, i) => p.feedTake({ message: { schema: 'orch.msg/2', id: 'm_ev' + i, from: WS, to: 'person', kind: 'state', subtype: 'item', state: { of: ITEM, ...state }, ...(relay ? { relay } : {}) } }));
    const st = p.itemState(ITEM), got = { value: st.value, where: st.where, from_relay: st.relay, ignored: st.ignored, gap: st.gap, label: p.stateLabel(st) };
    for (const [k, want] of Object.entries(c.result)) assert.deepStrictEqual(got[k], want, k);
    if (!('gap' in c.result)) assert.strictEqual(st.gap, false, 'no missing rev');
  });
}

const full = { title: 'Offer', status: 'active', running: false, checklist: [{ text: 'Write it', done: true }], done: 1, total: 1, history_tail: [], attachments: [{ kind: 'link', title: 'Offer page', url: 'https://example.com' }] };
const light = { light: true, title: 'Offer for Meier', status: 'review', running: true };
const page = (...ups) => {
  const p = feed();
  ups.forEach(([rev, ticket_view], i) => p.feedTake({ cursor: 'c' + i, message: { schema: 'orch.msg/2', id: 'm_t' + i, from: WS, to: 'person', kind: 'state', subtype: 'ticket', ticket: { id: 't_aaaaaa', owner: WS }, state: { rev, ticket_view } } }));
  return p.F.tview.get(WS + '/t_aaaaaa').view;
};
test('a Stop knows the last run its ticket named, also after that run ended (ORCH-5928)', () => {
  const p = feed(), tk = { id: 't_aaaaaa', owner: WS };
  const up = (id, rev, ticket_view) => p.feedTake({ message: { schema: 'orch.msg/2', id, from: WS, to: 'person', kind: 'state', subtype: 'ticket', ticket: tk, state: { rev, ticket_view } } });
  up('m_r1', 5, { ...full, run: { id: 'r_first01' } });
  p.feedTake({ message: { schema: 'orch.msg/2', id: 'm_stop1', from: 'ph_me00000001', to: WS, created_at: '2026-12-24T14:00:00Z', kind: 'command', subtype: 'stop_ticket', summary: 'Stop the helper', ticket: tk, command: { target: WS, ticket: tk, run: 'r_first01' } } });
  up('m_r2', 6, { light: true, running: false });
  assert.strictEqual(p.lastStop(WS, 't_aaaaaa').ran, 'r_first01');
  up('m_r3', 7, { light: true, running: true, run: { id: 'r_next01' } });
  up('m_r4', 8, { ...full });
  assert.strictEqual(p.lastStop(WS, 't_aaaaaa').ran, 'r_next01');
});
test('an answer the workspace does not take says why, once (ORCH-6617)', async () => {
  const said = [], names = ['R', 'DEV', 'D', 'toast', 'api', 'signedBody', 'render', 'walked', 'DKEY', 'relayNow', 'crypto', 'requestAnimationFrame'];
  const p = new Function(...names, SRC + "\nF.conn = 'live'; return { F, feedTake, v2Settle };")(R, { id: 'ph_me00000001' }, { ws: [], tickets: [] }, (t) => said.push(t), async () => ({}), async (m) => m, () => {}, () => {}, 1, () => Date.now(), globalThis.crypto, () => {});
  const state = (id, of, value, more) => p.feedTake({ message: { schema: 'orch.msg/2', id, from: WS, to: 'person', kind: 'state', subtype: 'item', state: { of, value, rev: 1, where: 'orch', at: '2026-12-28T21:54:56Z', ...more.state }, ...(more.relay ? { relay: {} } : {}) } });
  const card = (id) => ({ id, from: WS, kind: 'request', subtype: 'question' }), why = 'The workspace did not accept it: this browser is not tied to a person yet; the owner ties it in Settings, People.';
  await p.v2Settle(card(ITEM), 'red', () => ({ id: 'm_a1' }));
  state('m_s1', ITEM, 'answered', { relay: true, state: { where: 'browser' } });
  assert.deepStrictEqual(said, [], 'the relay only passes it on');
  state('m_s2', ITEM, 'expired', { state: { rev: 2, reason: why } });
  state('m_s3', ITEM, 'expired', { state: { rev: 3, reason: why } });
  assert.deepStrictEqual(said, [why]);
  state('m_s4', 'm_00000000000000q2', 'expired', { state: { reason: why } });
  await p.v2Settle(card('m_00000000000000q3'), 'red', () => ({ id: 'm_a2' }));
  state('m_s5', 'm_00000000000000q3', 'answered', { state: { reason: 'The answer that counts: Blue' } });
  assert.strictEqual(said.length, 1, 'not pressed here, or taken: nothing to say');
});
test('a light ticket update changes its own fields only, in any order of arrival', () => {
  const want = { ...full, title: 'Offer for Meier', status: 'review', running: true };
  assert.deepStrictEqual(page([5, full], [6, light]), want);
  assert.deepStrictEqual(page([6, light], [5, full]), want, 'the full page came late');
  assert.deepStrictEqual(page([5, full], [4, light]), full, 'an older light one changes nothing');
  assert.deepStrictEqual(page([5, full], [6, light], [7, { ...full, title: 'New', attachments: [] }]), { ...full, title: 'New', attachments: [] }, 'a newer full page replaces it');
  assert.deepStrictEqual(page([6, light]), light);
});
test('a second read from the start does not move the kept place back', () => {
  const p = feed(), m = (id) => ({ schema: 'orch.msg/2', id, from: WS, to: 'person', kind: 'message', subtype: 'note', summary: 'x' });
  p.feedTake({ cursor: 'c9', message: m('m_9') });
  p.feedTake({ cursor: 'c1', message: m('m_1') }, true);
  p.feedTake({ cursor: 'c9', message: m('m_9') }, true);
  assert.strictEqual(p.F.cursor, 'c9');
  assert.deepStrictEqual(p.F.rows.map((r) => r.id), ['m_9', 'm_1']);
});

// screens.js and offline.js themselves, with stand-ins for the parts of the page's script they call
const fnOf = (file, ...names) => {
  const src = fs.readFileSync(path.join(__dirname, file), 'utf8');
  return names.map((n) => { const a = src.search(new RegExp('^  (async )?function ' + n + '\\(', 'm')); assert.ok(a >= 0, n); return src.slice(a, src.indexOf('\n  }\n', a) + 4); }).join('\n');
};
test('a ticket chat line with a typed name stands on the other side with that name, one without stays mine', () => {
  const deps = { V: { answeredQ: {}, answered: {} }, D: { questions: [] }, R, DEV: { web: false }, status: () => 'working', isReviewQ: () => false, isCard: () => false, cardOpen: () => false, v2Of: () => [], lines: () => [],
    esc: (x) => String(x).replace(/&/g, '&amp;').replace(/</g, '&lt;'), rich: String, when: () => '08:00', ic: () => '', badge: () => '', awayNow: () => false, teamStrip: () => '', teamAddButton: () => '', newsRow: () => '', stopRow: () => '', composerHtml: () => '', olderRow: () => '', withFiles: (t) => t.view, awayHtml: () => '', personAvatar: () => '', sentFiles: () => '', fileChip: () => '', reviewed: {}, reviewTold: () => null, reviewedLines: () => [] };
  const ticketPane = new Function(...Object.keys(deps), fnOf('screens.js', 'bubble', 'ticketPane') + '\n  const linesHtml = (l) => l.map((x) => "@@" + bubble(x)).join("");\n  return ticketPane;')(...Object.values(deps));
  const say = (line) => { const h = ticketPane({ ws: WS, ticket: 't_1', title: 'Quote', view: { history_tail: [{ chat: true, at: '2026-12-24T08:00:00Z', who: 'Severin', ...line }] } }, { name: 'Print desk' }).split('@@')[1]; return { mine: / mine"/.test(h), from: (/msg-from">([^]*?)<\/span>/.exec(h) || [])[1] }; };
  assert.deepStrictEqual(say({ role: 'person', name: 'Anna', text: 'hi' }), { mine: false, from: 'Anna · not signed in' });
  assert.deepStrictEqual(say({ role: 'person', name: '<b>Anna', text: 'hi' }), { mine: false, from: '&lt;b>Anna · not signed in' });
  assert.deepStrictEqual(say({ role: 'person', name: 'You', text: 'hi' }), { mine: false, from: 'You · not signed in' }, 'a typed name proves nothing');
  assert.deepStrictEqual(say({ role: 'person', text: 'hi' }), { mine: true, from: undefined });
  assert.deepStrictEqual(say({ role: 'agent', who: 'Claude', text: 'hi' }), { mine: false, from: 'Helper' });
});
test('the news row shows only while a ticket rings, and says off until the person leaves', () => {
  const V = { settings: null, newsOff: null }, src = fs.readFileSync(path.join(__dirname, 'feed.js'), 'utf8');
  const line = /^  const newsOf = .*$/m.exec(src)[0];
  const { newsOf, newsRow } = new Function('V', 'ic', line + '\n' + fnOf('feed.js', 'newsRow') + '\n  return { newsOf, newsRow };')(V, () => '');
  const t = { id: WS + '|t_pots01', ws: WS, ticket: 't_pots01' };
  assert.strictEqual(newsRow(t), '', 'settings not read yet');
  V.settings = { speak: 'auto' };
  assert.strictEqual(newsRow(t), '', 'an older relay has no news');
  V.settings.ticket_news = [{ workspace: WS, ticket: 't_pots01', until: '2027-01-01T00:00:00Z', unseen: 2 }];
  assert.match(newsRow(t), /data-news-set="off"[^>]*>News on</);
  assert.strictEqual(newsOf(WS, 't_pots01').unseen, 2);
  assert.strictEqual(newsOf(WS, null), null, 'the workspace chat has none');
  assert.strictEqual(newsRow({ ...t, ticket: 't_other1' }), '');
  V.settings.ticket_news = []; V.newsOff = t.id;
  assert.match(newsRow(t), /data-news-set="on"[^>]*>News off</);
});
test('opening the app clears an icon number the worker raised while it slept', async () => {
  const icon = { n: 0 }, kept = {}, P = { subOn: true, badge: -1, pushState: '' };
  const navigator = { setAppBadge: async (n) => { icon.n = n; }, clearAppBadge: async () => { icon.n = 0; } };
  const deps = { SHARED: false, DEV: { id: 'ph_me00000001', web: true }, P, D: { loaded: true, ws: [] }, PUSHDB: 'p', navigator, needsItems: () => [], dbStore: async (_db, _mode, f) => f({ put: (v) => { kept.badge = v.badge; } }) };
  const { badgeSet, badgeAgain } = new Function(...Object.keys(deps), fnOf('offline.js', 'pushStateSave', 'badgeSet', 'badgeAgain') + '\n  return { badgeSet, badgeAgain };')(...Object.values(deps));
  badgeSet(0);
  icon.n = 1; kept.badge = 1; // the worker (sw.js) counted a question; it was answered on another device
  badgeSet(0); // the page's own draw: the number it set last is the same, so this alone changes nothing
  badgeAgain(); // after each load of the list
  await new Promise((ok) => setImmediate(ok));
  assert.deepStrictEqual([icon.n, kept.badge], [0, 0]);
});
test("the chat list leaves a group's text out, as the open chat does (ORCH-5891)", () => {
  const say = (id, at, body) => ({ message: { id, from: WS, to: 'phones', created_at: at, body } });
  const D = { messages: [say('m_1', '2026-12-24T08:00:00Z', { text: 'The offer is ready.' }), say('m_2', '2026-12-24T09:00:00Z', { text: 'Monday works for me.', group: { id: 'grp_t_1' }, by: 'other' })] };
  const deps = { D, R: require('./rules.js'), v2Of: () => [], isDev: (x) => /^(ph|dashboard)/.test(x), isMine: () => false, SOMEONE: 'Someone' };
  const wsLast = new Function(...Object.keys(deps), fnOf('screens.js', 'wsLast') + '\n  return wsLast;')(...Object.values(deps));
  assert.strictEqual(wsLast(WS).text, 'The offer is ready.');
  D.messages.shift();
  assert.strictEqual(wsLast(WS), null, 'only a group text: the chat itself is still empty');
});
test('the card of a request says what is asked without a click (ORCH-5849)', () => {
  const src = fs.readFileSync(path.join(__dirname, 'cards-v2.js'), 'utf8');
  const deps = { RANK: { open: 0 }, F: { busy: {} }, DKEY: 1, V: {}, QWORD: {}, itemState: () => ({ value: 'open' }), cardOpen: () => true, mayAct: () => true, tidOf: () => null, tById: () => null, wsOfItem: () => WS, settledLine: () => '', asksWords: () => false,
    esc: (x) => String(x).replace(/&/g, '&amp;').replace(/</g, '&lt;'), rich: (x) => String(x).replace(/&/g, '&amp;').replace(/</g, '&lt;') };
  const requestCard = new Function(...Object.keys(deps), src + '\n  return requestCard;')(...Object.values(deps));
  const card = (summary, details) => { const h = requestCard({ id: 'm_1', kind: 'request', subtype: 'question', summary, details, request: { options: [{ id: 'yes', label: 'Work on it' }] } }), i = h.indexOf('<details'); return i < 0 ? { shown: h, folded: '' } : { shown: h.slice(0, i), folded: h.slice(i, h.indexOf('</details>')) }; };
  const c = card('New request from Marketing:', '"Please <b>check the autumn prices."\n\nIf you say Work on it, a helper here works on it.');
  assert.match(c.shown, /"Please &lt;b>check the autumn prices\."/);
  assert.match(c.folded, /If you say Work on it/);
  assert.doesNotMatch(c.folded, /autumn/, 'said once');
  assert.strictEqual(card('New request from Marketing:', '"Only this."').folded, '', 'nothing left: no empty Details');
  const other = card('Plan ready. Start work?', 'Switch over on Friday.');
  assert.doesNotMatch(other.shown, /Friday/, 'a summary that says it all keeps its details folded');
  assert.match(other.folded, /Friday/);
});

// ORCH-5666: Ask for changes on a review round goes with the person's words; without them nothing is sent.
test('Ask for changes asks for the words and sends them in answer.text', async () => {
  const sent = [], said = [], box = { value: '', focus() { this.focused = true; }, setAttribute() {} };
  const m = { id: 'm_review0000000001', from: WS, chat: 'c1', kind: 'request', subtype: 'review', request: { options: [{ id: 'accept', label: 'accept' }, { id: 'changes', label: 'changes' }] } };
  const names = ['DKEY', 'NOKEY', 'cid', 'api', 'signedBody', 'toast', 'render', 'document', 'CSS', 'Cut', 'refreshSoon', 'store', 'relayNow'];
  const given = [true, '', () => 'c-1', async (_m, _p, b) => { sent.push(b); }, async (b) => b, (t) => said.push(t), () => {}, { querySelector: () => box, hidden: true, addEventListener() {} }, { escape: String }, class extends Error {}, () => {}, {}, Date.now];
  const answer = new Function('R', 'DEV', 'D', ...names, SRC + "\nF.conn = 'live'; return answer;")(R, { id: 'ph_me00000001' }, { ws: [], tickets: [] }, ...given);
  await answer(m, 'changes');
  assert.strictEqual(sent.length, 0); assert.ok(box.focused); assert.match(said[0], /Write what should change/);
  box.value = '  Use the new price. ';
  await answer(m, 'changes');
  assert.deepStrictEqual(sent[0].answer, { option: 'changes', label: 'changes', text: 'Use the new price.', client_id: 'c-1' });
  await answer(m, 'accept');
  assert.deepStrictEqual(sent[1].answer, { option: 'accept', label: 'accept', client_id: 'c-1' }, 'Accept takes no words');
});

// The card stands in the Needs you list and in its ticket at once: the words of the pressed one count, not the first box.
test('Ask for changes reads the words of the card that was pressed', async () => {
  const sent = [], said = [], mk = (value) => ({ value, focus() { this.focused = true; }, setAttribute() {} });
  const list = mk(''), ticket = mk('Use the new price.');
  const m = { id: 'm_review0000000002', from: WS, chat: 'c1', kind: 'request', subtype: 'review', request: { options: [{ id: 'accept', label: 'accept' }, { id: 'changes', label: 'changes' }] } };
  const names = ['DKEY', 'NOKEY', 'cid', 'api', 'signedBody', 'toast', 'render', 'document', 'CSS', 'Cut', 'refreshSoon', 'store', 'relayNow'];
  const given = [true, '', () => 'c-2', async (_m, _p, b) => { sent.push(b); }, async (b) => b, (t) => said.push(t), () => {}, { querySelector: () => list, hidden: true, addEventListener() {} }, { escape: String }, class extends Error {}, () => {}, {}, () => Date.now()];
  const answer = new Function('R', 'DEV', 'D', ...names, SRC + "\nF.conn = 'live'; return answer;")(R, { id: 'ph_me00000001' }, { ws: [], tickets: [] }, ...given);
  const pressed = (box) => ({ closest: () => ({ querySelector: () => box }) });
  await answer(m, 'changes', pressed(list));
  assert.strictEqual(sent.length, 0); assert.ok(list.focused);
  await answer(m, 'changes', pressed(ticket));
  assert.strictEqual(sent[0].answer.text, 'Use the new price.');
  assert.ok(!ticket.focused, 'sent, not asked again');
});

// ORCH-5928: a Stop is never a card or a line; the ticket's row reads the newest one, from any device of the person
test('a Stop stands on the ticket row only, with how it went', () => {
  const p = feed(), tk = { id: 't_aaaaaa', owner: WS }, base = { schema: 'orch.msg/2', to: WS, ticket: tk, chat: 'c_1' };
  const stop = (id, from, at, run) => p.feedTake({ message: { ...base, id, from, created_at: at, kind: 'command', subtype: 'stop_ticket', summary: 'Stop the helper', command: { target: WS, ticket: tk, run } } });
  assert.strictEqual(p.lastStop(WS, 't_aaaaaa'), null);
  stop('m_s1', 'ph_me00000001', '2026-12-24T14:00:00Z', 'r_first01');
  stop('m_s2', 'ph_other00001', '2026-12-24T14:03:00Z', 'r_second1');
  assert.deepStrictEqual([p.lastStop(WS, 't_aaaaaa').run, p.lastStop(WS, 't_aaaaaa').state], ['r_second1', 'open']);
  p.feedTake({ message: { schema: 'orch.msg/2', id: 'm_e1', from: WS, to: 'person', kind: 'state', subtype: 'item', state: { of: 'm_s2', value: 'finished', rev: 1, at: '2026-12-24T14:03:20Z' } } });
  assert.deepStrictEqual([p.lastStop(WS, 't_aaaaaa').state, p.lastStop(WS, 't_aaaaaa').at], ['finished', '2026-12-24T14:03:20Z']);
  assert.strictEqual(p.lastStop(WS, 't_bbbbbb'), null);
  assert.deepStrictEqual([p.v2Of(WS, 't_aaaaaa').length, p.v2Open(WS, 't_aaaaaa').length], [0, 0]);
});
test('the ticket row says what happens to the helper, and names a hostile word safely', () => {
  const row = (view, cmd, online = true, chat = []) => {
    const deps = { R, V: { sending: false }, F: { busy: {} }, DKEY: {}, isDev: (a) => /^ph_/.test(a), lastStop: () => cmd, reachable: () => online, awayNow: () => !online, status: () => 'working', when: (x) => x.slice(11, 16), esc: (x) => String(x).replace(/&/g, '&amp;').replace(/</g, '&lt;') };
    return new Function(...Object.keys(deps), fnOf('screens.js', 'stopRow') + '\n  return stopRow;')(...Object.values(deps))({ id: 'x', ws: WS, ticket: 't_1', view }, { name: 'Pilatus' }, chat);
  };
  const run = { id: 'r_abc123', since: '2026-12-24T14:02:00Z', doing: 'Renames <photos>' }, cmd = (state, more) => ({ run: run.id, state, age: 5, sent: '2026-12-24T14:03:00Z', at: '2026-12-24T14:03:09Z', ...more });
  assert.match(row({ run }, null), /The helper is working<\/strong><p>Renames &lt;photos> · since 14:02 · on Pilatus<\/p><\/div><button[^>]*data-stop-run/);
  assert.strictEqual(row({ running: true }, null), '', 'a workspace that names no run gets no Stop');
  assert.match(row({ run }, cmd('started')), /Stopping…/);
  assert.match(row({ run }, cmd('open'), false), /Will stop when the computer is back\./);
  assert.match(row({}, cmd('finished')), /Stopped at 14:03<\/strong><p>What is done stays done\.<\/p><\/div><button[^>]*data-continue-run[^>]*>Continue/);
  assert.match(row({ run }, cmd('refused', { reason: 'You may only read here' })), /Not stopped<\/strong><p>You may only read here<\/p><\/div><button[^>]*data-stop-run/);
  assert.strictEqual(row({}, cmd('finished'), true, [{ k: 'me', at: '2026-12-24T14:05:00Z' }]), '', 'the person wrote on');
});

test('a text sent with the key of this browser carries `general` in its envelope: the relay compares both (ORCH-6216)', async () => {
  const src = fs.readFileSync(path.join(__dirname, 'core.js'), 'utf8');
  const from = src.indexOf('  async function signedText('), fn = src.slice(from, src.indexOf('\n  }\n', from) + 4);
  const signedText = new Function('rid', 'DEV', 'signedBody', 'relayNow', `${fn}; return signedText;`)((p) => p + '1', { id: 'ph_1' }, async (m) => ({ envelope: m }), () => 1);
  const body = async (req) => (await signedText(req, [])).envelope.body;
  assert.deepStrictEqual(await body({ to: 'ws_a', client_id: 'c1', text: 'Hello', general: true }), { client_id: 'c1', general: true, text: 'Hello' });
  assert.deepStrictEqual(await body({ to: 'ws_a', client_id: 'c2', text: 'Hi', ticket: 't_1' }), { client_id: 'c2', text: 'Hi' });
});

test('a ticket from the old list takes a newer snapshot from the feed, never an older one (ORCH-6737)', () => {
  const D = { ws: [], tickets: [
    { id: WS + '/t_aaaaaa', at: '2026-12-30T10:00:00Z', view: { title: 'Flyer', status: 'active', running: true } },
    { id: WS + '/t_bbbbbb', at: '2026-12-30T12:00:00Z', view: { status: 'active', running: true } }] };
  const p = new Function('R', 'DEV', 'D', 'wsById', SRC + '\nreturn { feedTake, mergeV2Tickets };')(R, { id: 'ph_me00000001' }, D, () => null);
  for (const id of ['t_aaaaaa', 't_bbbbbb']) {
    p.feedTake({ message: { schema: 'orch.msg/2', id: 'm_' + id, from: WS, to: 'person', kind: 'state', subtype: 'ticket', created_at: '2026-12-30T11:00:00Z',
      ticket: { id, key: 'A-1' }, state: { rev: 2, light: true, ticket_view: { light: true, status: 'ready', started: true, running: false } } } });
  }
  p.mergeV2Tickets();
  assert.strictEqual(R.ticketStatus(D.tickets.find((t) => t.id === WS + '/t_aaaaaa').view, 0), 'paused');
  assert.strictEqual(D.tickets.find((t) => t.id === WS + '/t_aaaaaa').view.title, 'Flyer');
  assert.strictEqual(R.ticketStatus(D.tickets.find((t) => t.id === WS + '/t_bbbbbb').view, 0), 'working');
});
