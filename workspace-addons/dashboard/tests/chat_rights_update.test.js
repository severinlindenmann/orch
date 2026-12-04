// ORCH-3020: chat info's "Who may do what here" also shows the Always for update requests (update_orch, ORCH-3016),
// with who gave it, and offers Take back for it. Before, that Always was live but could only be seen in the terminal.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/ticketchat.js'), 'utf8');
const part = src.slice(src.indexOf('function tcMembersWs(t)'), src.indexOf('async function tcTakeBack(ws)'));
const tree = (tag, props, ...kids) => ({tag, props: props || {}, kids: kids.flat(Infinity).filter(k => k != null && k !== false)});
const words = n => typeof n === 'string' ? n : (n.kids || []).map(words).join(' ');
const find = (n, pred) => typeof n !== 'object' ? null : pred(n) ? n : (n.kids || []).map(k => find(k, pred)).find(Boolean) || null;
const all = (n, pred, out = []) => { if (typeof n === 'object') { if (pred(n)) out.push(n); (n.kids || []).forEach(k => all(k, pred, out)); } return out; };

function rights(always, snapshot = false) {
  const make = new Function('h', 'chatDm', 'chatObjects', 'chatAvatar', 'chatText', 'tcGroupOf', 'tcOthers', 'clean', 'name', 'date', 'iconEl', 'snapshot',
    part + '\nreturn tcRights;');
  const tcRights = make(tree, {contacts: [{ws: 'ws_kitchen001', name: 'Kitchen', always}]}, v => Array.isArray(v) ? v.filter(x => x && typeof x === 'object') : [],
    () => tree('avatar'), (tag, cls, text) => tree(tag, {className: cls}, text), () => ({}), () => [{ws: 'ws_kitchen001', name: 'Kitchen'}],
    s => String(s || ''), by => String(by).replace(/^human:/, ''), at => String(at).slice(0, 10), () => tree('icon'), snapshot);
  return find(tcRights({id: 't_abc123'}), n => n.props['data-key'] === 'right-ws_kitchen001');
}
const metas = row => all(row, n => n.props.className === 'meta').map(words);

test('an Always for update requests alone is shown with who gave it and Take back', () => {
  const row = rights([{id: 'g_0123456789abcdef', action: 'update_orch', created_by: 'human:Anna', created_at: '2026-12-04T08:00:00Z'}]);
  assert.match(words(row), /Kitchen\s+may have orch updated here without asking you/);
  assert.deepEqual(metas(row), ['Always · given by Anna · 2026-12-04']);
  assert.ok(find(row, n => n.props['data-chat-action'] === 'take-back'), 'Take back is offered');
});

test('with other rules it is named in the same sentence', () => {
  const row = rights([{id: 'g_0123456789abcdef', action: 'make_ticket', created_by: 'human:Anna', created_at: '2026-12-01T08:00:00Z'},
    {id: 'g_1123456789abcdef', action: 'update_orch', created_by: 'human:Anna', created_at: '2026-12-04T08:00:00Z'}]);
  assert.match(words(row), /may open new requests and have orch updated here without asking you/);
  assert.deepEqual(metas(row), ['Always · given by Anna · 2026-12-01']);
});

test('rules given by different people each say who gave them', () => {
  const row = rights([{id: 'g_0123456789abcdef', action: 'start_ticket', created_by: 'human:Anna', created_at: '2026-12-01T08:00:00Z'},
    {id: 'g_1123456789abcdef', action: 'update_orch', created_by: 'human:Ben', created_at: '2026-12-04T08:00:00Z'}]);
  assert.deepEqual(metas(row), ['Always, start tickets · given by Anna · 2026-12-01', 'Always, have orch updated · given by Ben · 2026-12-04']);
});

test('without an Always the workspace asks first, and an unknown rule is not shown', () => {
  for (const always of [[], [{id: 'g_0123456789abcdef', action: 'something_new', created_by: 'human:Anna'}]]) {
    const row = rights(always);
    assert.match(words(row), /asks you before it starts something here/);
    assert.deepEqual(metas(row), []);
    assert.equal(find(row, n => n.props['data-chat-action'] === 'take-back'), null);
  }
});
