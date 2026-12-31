// A browser the dashboard does not know (401), or one Personal refuses (403), must see the sign-in notice, not the
// "can't be shown right now / Reload the page" error (a reload never helps).
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const SRC = fs.readFileSync(process.env.PERSONAL_JS || path.join(__dirname, '..', 'src', 'orch_personal', 'web', 'personal.js'), 'utf8');

function node(tag) {
  return {tag, className: '', children: [], attrs: {}, hidden: false, textContent: '',
    append(...k) { this.children.push(...k.filter(c => c != null)); },
    replaceChildren(...k) { this.children = k.filter(c => c != null); },
    setAttribute(n, v) { this.attrs[n] = v; }, addEventListener() {}, firstChild: {}, get text() {
      return this.textContent + this.children.map(c => typeof c === 'string' ? c : c.text || '').join(' ');
    }};
}

async function run(status, body = null, errBody = null) {
  const ids = {};
  const document = {
    documentElement: {dataset: {prefix: ''}},
    getElementById: id => ids[id] || (ids[id] = node(id)),
    createElement: node,
  };
  const fetch = async () => body ? {ok: true, status: 200, json: async () => body}
    : {ok: false, status, json: async () => { if (errBody) return errBody; throw new Error('not json'); }};
  const ctx = vm.createContext({document, fetch, addEventListener() {}, location: {pathname: '/', hash: ''},
    AbortSignal: {timeout: () => undefined}, Node: Object, window: {}, decodeURIComponent, setTimeout: () => 1});
  vm.runInContext(SRC, ctx);
  await new Promise(r => setTimeout(r, 20));
  return body || errBody && errBody.whole ? ids : ids.view.text;
}

for (const status of [401, 403]) {
  test(`status ${status} shows the sign-in notice`, async () => {
    const text = await run(status);
    assert.match(text, /Sign in to see Personal/);
    assert.match(text, /sign-in link from orch/);
    assert.doesNotMatch(text, /Reload the page/);
  });
}

// ORCH-3948: signed in to the dashboard as someone who is not the owner: say whose Personal it is, no sign-in notice
test('403 with an owner says whose Personal it is', async () => {
  const text = await run(403, null, {error: 'Only Sev can open Personal here. You are signed in as someone else.', owner: 'Sev'});
  assert.match(text, /This is Sev’s Personal/);
  assert.match(text, /Only Sev can open Personal here/);
  assert.doesNotMatch(text, /Sign in to see Personal|Reload the page/);
});
test('403 with no owner name still does not ask for a sign-in', async () => {
  const text = await run(403, null, {error: 'Only the person who runs this workspace can open Personal here. You are signed in as someone else.', owner: ''});
  assert.match(text, /This Personal is not yours/);
  assert.doesNotMatch(text, /Sign in to see Personal/);
});

test('a server error offers Try again, never the sign-in', async () => {
  const text = await run(500);
  assert.match(text, /can’t be shown right now/);
  assert.match(text, /could not be read just now/);
  assert.match(text, /Try again/);
});

// ORCH-1697: "Add a part" showed twice on Home (the heading's link and the tile)
const texts = n => typeof n === 'string' ? [n] : [n.textContent, ...n.children.flatMap(texts)];
test('home with parts says Add a part once: the tile, not the heading link too', async () => {
  const ids = await run(200, {can_add: ['mail'], parts: [{part: 'notes', label: 'Notes', glance: 'x'}], needs_you: [], activity: [], ways: []});
  assert.equal(texts(ids.view).filter(t => t === 'Add a part').length, 1, 'the tile is the one Add a part');
  assert.equal(ids['add-link'].hidden, true);
});
test('home with nothing added keeps the heading link: the first-note card points to it', async () => {
  const ids = await run(200, {can_add: ['notes'], parts: [], needs_you: [], activity: [], ways: []});
  assert.equal(ids['add-link'].hidden, false);
  assert.ok(!texts(ids.view).includes('Add a part'));
});

// ORCH-6558: on a Personal that is not yours the button led to the same refusal again
test('no Add a part on a Personal that is not yours', async () => {
  const ids = await run(403, null, {error: 'Only Sev can open Personal here.', owner: 'Sev', whole: true});
  assert.equal(ids['add-link'].hidden, true);
});
