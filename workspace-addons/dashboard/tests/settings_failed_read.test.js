'use strict';
// ORCH-4856: a part of Settings that could not be read says so with Try again. It never says "None yet", and it is asked
// again by itself at most once a minute, although every answer draws the page and every drawing asks.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/settings.js'), 'utf8');
const cut = (from, to) => { const a = src.indexOf(from), b = src.indexOf(to, a); assert.ok(a >= 0 && b > a, from); return src.slice(a, b); };

function page(draw, answer) {
  const h = (tag, attrs, ...kids) => ({tag, attrs: attrs || {}, dataset: {}, kids: kids.flat(9).filter(Boolean)});
  const c = {now: 1e12, calls: [], answer, draws: 0, tree: null};
  const ctx = vm.createContext({h, settingsText: h, snapshot: false, settingsTab: 'signin', window: {}, console, setTimeout,
    array: v => Array.isArray(v) ? v : [], route: () => ({kind: 'settings'}), button: (text, cls, click) => Object.assign(h('button', {}, text), {click}),
    aboutLoading: () => h('p', {}, 'Loading'), deviceLinkCard: () => null, fmtAgo: x => x, clean: x => x, Date: class extends Date { static now() { return c.now; } },
    // an endless retry stops here with no answer, so the counts below fail (a throw would be read as one more failed read)
    fetch: url => { c.calls.push(url); return c.calls.length < 50 ? c.answer(url) : new Promise(() => {}); },
    render: () => { c.draws += 1; c.tree = ctx.draw(); }});
  vm.runInContext(cut('const allowedUi', 'async function allowedRemove') + cut('const signinUi', '// POST a change')
    + cut('function passwordCard()', '// Kept only in the open dialog') + '\nfunction draw() { return ' + draw + '; }', ctx);
  c.render = async () => { ctx.render(); await c.rest(); };
  c.rest = () => new Promise(done => setTimeout(done, 15));
  c.text = () => JSON.stringify(c.tree);
  c.retries = () => { const out = [], walk = n => { if (Array.isArray(n)) n.forEach(walk); else if (n && n.kids) { if (n.tag === 'button' && n.kids[0] === 'Try again') out.push(n); n.kids.forEach(walk); } }; walk(c.tree); return out; };
  return c;
}
const refuse = async () => ({ok: false, status: 503, json: async () => ({}), text: async () => '[Errno 13] /x'});
const gone = async () => { throw new TypeError('Failed to fetch'); };
const json = body => ({ok: true, status: 200, json: async () => body});

test('Allowed without asking: a failed read says so with Try again, never "None yet"', async () => {
  for (const bad of [refuse, gone, async () => json({}), async () => json(null)]) {
    const p = page('allowedCard()', bad);
    await p.render();
    assert.match(p.text(), /could not be loaded/);
    assert.doesNotMatch(p.text(), /None yet|Errno|Failed to fetch/);
    assert.equal(p.calls.length, 1);
    await p.render();
    assert.equal(p.calls.length, 1, 'not asked again within the minute');
    p.now += 60001;
    await p.render();
    assert.equal(p.calls.length, 2);
    p.answer = async () => json({allowed: []});
    p.retries()[0].click();
    assert.match(p.text(), /Loading/, 'Try again shows it is on its way');
    await p.rest();
    assert.equal(p.calls.length, 3);
    assert.match(p.text(), /None yet/, 'a list that was read and is empty');
  }
});

test('Sign-in: reads that fail are asked once a minute, not without a pause', async () => {
  for (const bad of [refuse, gone]) {
    const p = page('signinPanel()', bad);
    await p.render();
    await p.rest();
    assert.deepEqual([...p.calls].sort(), ['/session/list', '/signin/people']);
    assert.match(p.text(), /The signed-in devices could not be loaded/);
    assert.equal(p.retries().length, 1, 'one Try again for both');
    p.now += 59000;
    await p.render();
    assert.equal(p.calls.length, 2);
    p.now += 1001;
    await p.render();
    assert.equal(p.calls.length, 4);
    p.answer = async url => json(url === '/session/list' ? {sessions: []} : {people: []});
    p.retries()[0].click();
    await p.rest();
    assert.equal(p.calls.length, 6, 'Try again asks both at once');
    assert.match(p.text(), /No device is signed in/);
    assert.equal(p.retries().length, 0);
  }
});

test('Sign-in: only the people did not load: their part says so with its own Try again', async () => {
  const p = page('signinPanel()', async url => url === '/session/list' ? json({sessions: []}) : refuse());
  await p.render();
  assert.match(p.text(), /people who sign in with a password could not be loaded/);
  assert.equal(p.retries().length, 1);
  p.answer = async () => json({people: []});
  p.retries()[0].click();
  assert.equal(p.retries()[0].disabled, true, 'busy while it is asked');
  await p.rest();
  assert.equal(p.retries().length, 0);
  assert.equal(p.calls.length, 3);
});

test('ORCH-4924: a person who is not the owner reads whose list it is, never "None yet"', async () => {
  const p = page('allowedCard()', async () => json({allowed: [], owner_only: true}));
  await p.render();
  assert.match(p.text(), /Only the owner sees this list/);
  assert.doesNotMatch(p.text(), /None yet|could not be loaded/);
  await p.render();
  assert.equal(p.calls.length, 1);
});
