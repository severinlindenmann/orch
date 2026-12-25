// The one feed's folding (feed.js itself, ORCH-5602): the contract's own cases for the state of an item
// (contracts/vectors/message-standard-fanout-v1.json `fold`) and a ticket page from full and light updates in any order.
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
const feed = () => new Function('R', 'DEV', 'D', SRC + '\nreturn { F, feedTake, itemState, stateLabel };')(R, { id: 'ph_me00000001' }, { ws: [], tickets: [] });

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
