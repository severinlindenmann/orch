// ORCH-4537: the signed-in sites on the Browser page (pages/browsesignins.js): one click forgets one site, all of them
// asks once more in place, and before the first sign-in the page says what to expect.
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

global.window = {orch: {toast: (text) => { global.toasted = text; }}};
global.liveBrowseJSON = s => { try { return JSON.parse(s); } catch { return null; } };
global.browseList = {doc: {screen: null}};
global.h = (tag, props, ...kids) => ({tag, props: props || {}, kids: kids.flat()});
global.clean = s => String(s);
global.stateNote = (title) => global.h('note', {}, title);
global.render = () => {};
global.document = {addEventListener: (_t, f) => { global.clicked = f; }};
const s = require(path.join(__dirname, '../src/orch_dashboard/web/pages/browsesignins.js'));

const all = (node, out = []) => { if (node && typeof node === 'object') { out.push(node); (node.kids || []).forEach(k => all(k, out)); } return out; };
const words = node => all(node).flatMap(n => n.kids).filter(k => typeof k === 'string').join(' | ');
const button = (node, act) => all(node).find(n => n.props['data-signin-act'] === act);
const click = node => global.clicked({target: {closest: () => ({dataset: {signinAct: node.props['data-signin-act'], site: node.props['data-site']}})}});
const tick = () => new Promise(r => setImmediate(r));

function answers(...list) {
  const calls = [];
  global.fetch = async (url, init) => { calls.push([url, init && JSON.parse(init.body)]); const [ok, body] = list.shift(); return {ok, status: ok ? 200 : 409, json: async () => body, text: async () => typeof body === 'string' ? body : JSON.stringify(body)}; };
  return calls;
}
function fresh(doc) { Object.assign(s.browseSignins, {doc, at: Date.now(), busy: false, failed: false, error: '', forgetting: '', sure: false}); }

test('no card where there is no shared browser', () => {
  fresh({on: true, shared: false, sites: []});
  assert.equal(s.browseSigninsCard(), null);
});

test('one click forgets one site; the list is what the server says is left', async () => {
  fresh({on: true, shared: true, sites: ['a.example', 'b.example']});
  const calls = answers([true, {sites: ['b.example']}]);
  click(button(s.browseSigninsCard(), 'forget'));
  await tick(); await tick();
  assert.deepEqual(calls, [['/api/browse/signins', {site: 'a.example', all: false}]]);
  assert.deepEqual(s.browseSignins.doc.sites, ['b.example']);
  assert.match(global.toasted, /a\.example/);
});

test('forget all asks once more, and Cancel keeps every sign-in', async () => {
  fresh({on: true, shared: true, sites: ['a.example']});
  const calls = answers([true, {sites: []}]);
  click(button(s.browseSigninsCard(), 'ask-all'));
  assert.equal(calls.length, 0);
  click(button(s.browseSigninsCard(), 'keep'));
  assert.equal(button(s.browseSigninsCard(), 'all'), undefined);
  click(button(s.browseSigninsCard(), 'ask-all'));
  click(button(s.browseSigninsCard(), 'all'));
  await tick(); await tick();
  assert.deepEqual(calls, [['/api/browse/signins', {site: '', all: true}]]);
  assert.match(words(s.browseSigninsCard()), /No sign-in kept/);
});

test('a refused Forget keeps the list and says why', async () => {
  fresh({on: true, shared: true, sites: ['a.example']});
  answers([false, 'Only a person forgets a sign-in.']);
  click(button(s.browseSigninsCard(), 'forget'));
  await tick(); await tick();
  assert.deepEqual(s.browseSignins.doc.sites, ['a.example']);
  assert.match(words(s.browseSigninsCard()), /Only a person/);
});

test('before the first sign-in the page says what to expect, once', () => {
  fresh({on: true, shared: true, sites: []});
  assert.match(words(s.browseSigninsCard()), /ask for extra checks/);
  global.browseList.doc = {screen: {tickets: []}};     // the browser is on the page: it is said there
  assert.doesNotMatch(words(s.browseSigninsCard()), /extra checks/);
  assert.match(words(s.browseFirstNote()), /extra checks/);
  fresh({on: true, shared: true, sites: ['a.example']});
  assert.equal(s.browseFirstNote(), null);
  global.browseList.doc = {screen: null};
});

test('in locked mode the kept logins stay listed and only all of them can be forgotten', () => {
  fresh({on: true, shared: true, locked: true, sites: ['a.example']});
  const card = s.browseSigninsCard();
  assert.match(words(card), /a\.example/);
  assert.doesNotMatch(words(card), /Every ticket can use these/);
  assert.equal(button(card, 'forget'), undefined);
  assert.ok(button(card, 'ask-all'));
  fresh({on: true, shared: true, locked: true, sites: []});  // no first sign-in to prepare for
  assert.equal(s.browseFirstNote(), null);
});

test('a list that does not load keeps the last one', async () => {
  fresh({on: true, shared: true, sites: ['a.example']});
  answers([true, {on: true, shared: true}]);
  await s.browseSigninsLoad();
  assert.deepEqual(s.browseSignins.doc.sites, ['a.example']);
});

test('full test: only the owner asks for the sign-ins; for another person nothing is asked, so nothing is refused', async () => {
  global.ownerOnly = {known: true, may: {ops: [], acts: [], why: 'Only the owner.'}};
  let asked = 0; global.fetch = async () => { asked++; return {ok: true, json: async () => ({on: true, shared: true, sites: ['a.example']})}; };
  fresh(null);
  await s.browseSigninsLoad();
  assert.deepEqual([asked, s.browseSignins.busy], [0, false]);
  global.ownerOnly = {known: false, may: null};  // the page still reads who is signed in
  fresh(null);
  const going = s.browseSigninsLoad();
  await tick(); assert.equal(asked, 0);
  global.ownerOnly.known = true;
  await going; assert.equal(asked, 1);
  assert.deepEqual(s.browseSignins.doc.sites, ['a.example']);
  delete global.ownerOnly;
});
