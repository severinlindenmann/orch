const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const WEB = path.join(__dirname, '../src/orch_dashboard/web');
const VEC = JSON.parse(fs.readFileSync(path.join(__dirname, '../../../contracts/vectors/look-v1.json'), 'utf8'));

function load() {
  const listeners = [];
  const ctx = {
    TextEncoder, Array, Math, JSON, Object, String, encodeURIComponent, console,
    localStorage: {getItem: () => null, setItem() {}},
    document: {querySelector: () => null, addEventListener() {}, createElement: () => ({}), title: ''},
    window: {addEventListener: (n, f) => listeners.push([n, f]), dispatchEvent() {}},
  };
  ctx.window.window = ctx.window;
  vm.createContext(ctx);
  vm.runInContext(fs.readFileSync(path.join(WEB, 'look-icons.js'), 'utf8'), ctx);
  vm.runInContext(fs.readFileSync(path.join(WEB, 'look.js'), 'utf8'), ctx);
  return ctx.window;
}

test('generated data has the 100 icons and 12 colours', () => {
  const w = load();
  assert.equal(Object.keys(w.OrchLookData.icons).length, 100);
  assert.equal(w.OrchLookData.colors.length, 12);
  assert.ok(w.OrchLookData.icons.wallet.b.includes('<path'));
});

test('the default colour and letter follow vectors/look-v1.json', () => {
  const L = load().OrchLook;
  for (const v of VEC.default) {
    assert.equal(L.defaultColor(v.name), v.color, v.name);
    assert.equal(L.letter(v.name), v.letter, v.name);
  }
});

test('unknown icon or colour falls back to the defaults (render vectors)', () => {
  const L = load().OrchLook;
  for (const v of VEC.render) {
    const r = L.resolve({icon: v.icon, color: v.color}, v.name);
    assert.equal(r.icon, v.shown.icon, v.why);
    assert.equal(r.color, v.shown.color, v.why);
  }
});

test('the favicon is a data SVG with the icon, and the letter is escaped', () => {
  const L = load().OrchLook;
  const icon = decodeURIComponent(L.faviconHref({icon: 'wallet', color: 'amber'}, 'Finance'));
  assert.ok(icon.startsWith('data:image/svg+xml,<svg') && icon.includes('#fbbf24') && !icon.includes('<text'));
  const letter = decodeURIComponent(L.faviconHref({icon: null, color: null}, '<b>x'));
  assert.ok(letter.includes('<text') && !letter.includes('<b>'));
  assert.ok(letter.includes('>?</text>') || letter.includes('>B</text>'));
});

test('the icon picker names places in plain words, not relay or publish', () => {
  const s = fs.readFileSync(path.join(WEB, 'look.js'), 'utf8');
  assert.ok(s.includes("prev(32, 'In the dashboard, on your phone and on shared pages')"));
  assert.ok(s.includes("'Shown in the dashboard, on your phone and on shared pages.'"));
  assert.ok(s.includes("'Saved. Your phone and shared pages show it at their next refresh.'"));
  const picker = s.slice(s.indexOf('function picker()'), s.indexOf('// ---- Workspace profile card'));
  for (const m of picker.match(/'[^'\n]*'/g)) assert.equal(/\b(relay|publish)\b/i.test(m), false, m);
});

test('look.js and switcher.js never use innerHTML or insertAdjacentHTML', () => {
  for (const f of ['look.js', 'switcher.js', 'places.js']) {
    const s = fs.readFileSync(path.join(WEB, f), 'utf8');
    assert.equal(/innerHTML|insertAdjacentHTML|outerHTML|document\.write/.test(s), false, f);
  }
});

function fakeDom(w) {
  const mk = tag => ({tag, attrs: {}, kids: [], className: '', setAttribute(k, v) { this.attrs[k] = v; }, append(...k) { this.kids.push(...k.map(x => typeof x === 'string' ? {text: x} : x)); }});
  w.document.createElement = mk;
  w.document.importNode = () => mk('svg');
  w.DOMParser = class { parseFromString() { return {documentElement: mk('svg')}; } };
}
function all(node, out = []) { if (node && node.kids) { out.push(node); node.kids.forEach(k => all(k, out)); } return out; }
const textOf = node => (node.text != null ? node.text : (node.kids || []).map(textOf).join(''));

test('the icon picker opens behind Change with 12 icons, More icons and one preview; the summary follows the choice', () => {
  let clicks = null, stateListener = null;
  const c = {TextEncoder, Array, Math, JSON, Object, String, encodeURIComponent, console, Set, CustomEvent: class { constructor(n) { this.type = n; } },
    localStorage: {getItem: () => null, setItem() {}},
    document: {querySelector: () => null, addEventListener: (n, f) => { if (n === 'click') clicks = f; }, title: ''},
    window: {addEventListener: (n, f) => { if (n === 'orch:state') stateListener = f; }, dispatchEvent() {}}};
  c.window.window = c.window;
  fakeDom(c);
  vm.createContext(c);
  vm.runInContext(fs.readFileSync(path.join(WEB, 'look-icons.js'), 'utf8'), c);
  vm.runInContext(fs.readFileSync(path.join(WEB, 'look.js'), 'utf8'), c);
  stateListener({detail: {look: {icon: 'wallet', color: 'amber', set_by: 'human'}, workspace: 'Finance'}});
  const L = c.window.OrchLook;
  let tree = all(L.profileCard());
  assert.equal(tree.some(x => x.className === 'lk-picker'), false, 'closed at first');
  const change = tree.find(x => x.attrs['data-lk'] === 'open');
  assert.equal(textOf(change), 'Change');
  const click = lk => clicks({target: {closest: () => ({dataset: {lk: lk.lk, v: lk.v}, disabled: false})}});
  click({lk: 'open'});
  tree = all(L.profileCard());
  assert.equal(tree.filter(x => x.className === 'lk-tile').length, 13, 'first letter + 12 icons');
  assert.equal(tree.some(x => x.attrs.role === 'tablist'), false, 'groups stay folded');
  assert.equal(textOf(tree.find(x => x.attrs['data-lk'] === 'more')), 'More icons');
  assert.equal(tree.filter(x => x.className === 'lk-pv-row').length, 1, 'a single preview');
  assert.equal(tree.some(x => x.attrs['data-lk'] === 'open'), false);
  const order = () => all(L.profileCard()).filter(x => x.className === 'lk-tile').map(x => x.attrs['data-v']);
  const before = order();
  click({lk: 'icon', v: before[6]});
  assert.deepEqual(order(), before, 'picking an icon keeps the tiles in place');
  click({lk: 'icon', v: ''});
  tree = all(L.profileCard());
  assert.match(textOf(tree.find(x => x.attrs['data-testid'] === 'look-summary')), /^First letter · /);
  click({lk: 'more'});
  tree = all(L.profileCard());
  assert.ok(tree.some(x => x.attrs.role === 'tablist'));
  assert.equal(textOf(tree.find(x => x.attrs['data-lk'] === 'more')), 'Fewer icons');
});

test('the owner row shows the chosen person, stays local and is plain text', () => {
  const s = fs.readFileSync(path.join(WEB, 'look.js'), 'utf8');
  assert.ok(s.includes("owner = clean(e.detail && e.detail.people && e.detail.people.me) || null;"));
  assert.ok(s.includes("owner || 'Not set'"));
  assert.ok(s.includes('it is not sent to other workspaces'));
  assert.ok(s.includes('ownerRow(),'));
});

function cardEnv(lookExtra, settings, answer, sessionStorage) {
  let clicks = null, stateListener = null, inputs = null;
  const acts = [];
  const c = {TextEncoder, Array, Math, JSON, Object, String, encodeURIComponent, console, Set, CustomEvent: class { constructor(n) { this.type = n; } },
    localStorage: {getItem: () => null, setItem() {}},
    document: {querySelector: () => null, addEventListener: (n, f) => { if (n === 'click') clicks = f; if (n === 'input') inputs = f; }, title: ''},
    window: {addEventListener: (n, f) => { if (n === 'orch:state') stateListener = f; }, dispatchEvent() {}, sessionStorage,
      orchAct: async (op, args) => { acts.push([op, args]); return answer && answer[op] ? answer[op] : {ok: true}; }}};
  c.window.window = c.window;
  fakeDom(c);
  vm.createContext(c);
  vm.runInContext(fs.readFileSync(path.join(WEB, 'look-icons.js'), 'utf8'), c);
  vm.runInContext(fs.readFileSync(path.join(WEB, 'look.js'), 'utf8'), c);
  stateListener({detail: {look: {icon: 'wallet', color: 'amber', set_by: 'human', service: null, tags: [], ...lookExtra}, workspace: 'Finance', settings}});
  const click = (lk, v) => clicks({target: {closest: () => ({dataset: {lk, v}, disabled: false})}});
  const type = (k, value) => inputs({target: {dataset: {lkInput: k}, value}});
  return {L: c.window.OrchLook, click, type, acts};
}

test('the profile card shows name, one description, icon and colour; no relay words without a relay', () => {
  const {L} = cardEnv({description: 'From the relay'}, {ws_name: 'Finance HQ', ws_description: 'Bills and taxes'});
  const tree = all(L.profileCard());
  assert.equal(textOf(tree.find(x => x.attrs['data-key'] === 'pf-name-value')), 'Finance HQ');
  assert.equal(textOf(tree.find(x => x.attrs['data-key'] === 'pf-description-value')), 'Bills and taxes');
  assert.ok(tree.some(x => x.attrs['data-lk'] === 'open'), 'icon and colour live in the card');
  assert.equal(tree.some(x => x.attrs['data-key'] === 'pf-tags-row'), true, 'tags live in the workspace too');
  assert.equal(/relay|publish/i.test(textOf(L.profileCard())), false);
});

test('without a relay the card shows and saves the workspace tags', async () => {
  const {L, click, type, acts} = cardEnv({}, {ws_name: 'Finance', ws_description: 'Old', ws_tags: ['money', 'BAD TAG']});
  const row = all(L.profileCard()).find(x => x.attrs['data-key'] === 'pf-tags-row');
  assert.match(textOf(row), /money/);
  click('pf-edit'); type('tag', 'Taxes'); click('tag-add');
  await click('pf-save');
  await new Promise(r => setTimeout(r, 10));
  assert.deepEqual(JSON.parse(JSON.stringify(acts)), [['workspace.set', {field: 'tags', text: 'money,bad-tag,taxes'}]]);
});

test('Save sends the local fields, then proposes description and tags to the relay', async () => {
  const {L, click, type, acts} = cardEnv({service: 'relay', tags: ['a'], relay_name: 'Finance on relay', waiting: false}, {ws_name: 'Finance', ws_description: 'Old'});
  let text = textOf(L.profileCard());
  assert.match(text, /Name on Relay: Finance on relay — set by the Relay owner/);
  assert.match(text, /Live on Relay/);
  click('pf-edit');
  type('name', 'Finance 2'); type('description', 'New line'); type('tag', 'Money Stuff');
  click('tag-add');
  await click('pf-save');
  await new Promise(r => setTimeout(r, 10));
  assert.deepEqual(JSON.parse(JSON.stringify(acts)), [
    ['workspace.set', {field: 'name', text: 'Finance 2'}],
    ['workspace.set', {field: 'description', text: 'New line'}],
    ['workspace.set', {field: 'tags', text: 'a,money-stuff'}],
    ['look.profile', {service: 'relay', description: 'New line', tags: ['a', 'money-stuff']}],
  ]);
  text = textOf(L.profileCard());
  assert.match(text, /Waiting for the Relay owner’s OK/);
  assert.match(text, /Proposed: “New line”/);
});

test('without a relay Save changes only the local description', async () => {
  const {L, click, type, acts} = cardEnv({}, {ws_name: 'Finance', ws_description: 'Old'});
  click('pf-edit'); type('description', 'New');
  await click('pf-save');
  await new Promise(r => setTimeout(r, 10));
  assert.deepEqual(JSON.parse(JSON.stringify(acts)), [['workspace.set', {field: 'description', text: 'New'}]]);
});

const PROPOSAL = {'workspace.propose': {ok: true, state: {proposal: {name: 'Home Money', description: 'Bills and taxes at home.', tags: ['bills', 'Taxes'], icon: 'receipt'}}}};

test('Suggest fills the edit fields with the proposal and saves nothing by itself', async () => {
  const {L, click, acts} = cardEnv({icon: null, color: null, set_by: null}, {ws_name: '', ws_description: ''}, PROPOSAL);
  assert.ok(all(L.profileCard()).some(x => x.attrs['data-lk'] === 'pf-suggest'), 'the button is in the card');
  await click('pf-suggest');
  assert.deepEqual(JSON.parse(JSON.stringify(acts)), [['workspace.propose', {}]], 'only the read-only proposal ran');
  const tree = all(L.profileCard());
  assert.equal(tree.find(x => x.attrs['data-key'] === 'pf-name').attrs.value, 'Home Money');
  assert.equal(tree.find(x => x.attrs['data-key'] === 'pf-description').attrs.value, 'Bills and taxes at home.');
  assert.match(textOf(tree.find(x => x.attrs['data-key'] === 'pf-tags')), /bills.*taxes/);
  assert.match(textOf(L.profileCard()), /Suggested: Receipt/);
  assert.match(textOf(L.profileCard()), /Nothing is saved until then/);
  click('pf-cancel');
  assert.deepEqual(JSON.parse(JSON.stringify(acts)).map(a => a[0]), ['workspace.propose'], 'Cancel saves nothing');
});

test('Save after Suggest saves the fields as edited, and the suggested icon', async () => {
  const {click, type, acts} = cardEnv({icon: null, color: 'amber', set_by: null}, {ws_name: '', ws_description: ''}, PROPOSAL);
  await click('pf-suggest');
  type('name', 'Our Money');
  await click('pf-save');
  await new Promise(r => setTimeout(r, 10));
  assert.deepEqual(JSON.parse(JSON.stringify(acts)), [
    ['workspace.propose', {}],
    ['workspace.set', {field: 'name', text: 'Our Money'}],
    ['workspace.set', {field: 'description', text: 'Bills and taxes at home.'}],
    ['workspace.set', {field: 'tags', text: 'bills,taxes'}],
    ['look.set', {icon: 'receipt', color: 'amber'}],
  ]);
});

test('Keep current drops the suggested icon; an icon the person picked is never replaced', async () => {
  let env = cardEnv({icon: null, color: null, set_by: null}, {ws_name: '', ws_description: ''}, PROPOSAL);
  await env.click('pf-suggest'); env.click('pf-icon-keep'); await env.click('pf-save');
  await new Promise(r => setTimeout(r, 10));
  assert.equal(JSON.parse(JSON.stringify(env.acts)).some(a => a[0] === 'look.set'), false);
  env = cardEnv({icon: 'wallet', color: 'amber', set_by: 'human'}, {ws_name: '', ws_description: ''}, PROPOSAL);
  await env.click('pf-suggest');
  assert.doesNotMatch(textOf(env.L.profileCard()), /Suggested:/);
});

test('a second Save while the first is still sending does nothing', async () => {
  const {L, click, type, acts} = cardEnv({service: 'relay', tags: [], waiting: false}, {ws_name: 'Finance', ws_description: 'Old'});
  click('pf-edit'); type('description', 'New');
  const first = click('pf-save');
  await Promise.resolve(); await Promise.resolve();  // the first Save is between two of its sends
  const second = click('pf-save');
  await Promise.all([first, second]);
  await new Promise(r => setTimeout(r, 10));
  assert.deepEqual(JSON.parse(JSON.stringify(acts)).map(a => a[0]), ['workspace.set', 'look.profile']);
});

function memoryStorage() {
  const m = new Map();
  return {getItem: k => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, String(v)), removeItem: k => m.delete(k), m};
}

test('a reload between the name and the description write brings the typed profile back (#1402)', async () => {
  const store = memoryStorage();
  // the name write reaches the server, then the page reloads before its answer: the description is never sent
  const first = cardEnv({}, {ws_name: 'Finance', ws_description: 'Old'}, {'workspace.set': new Promise(() => {})}, store);
  first.click('pf-edit'); first.type('name', 'Finance 2'); first.type('description', 'New line');
  void first.click('pf-save');
  await new Promise(r => setTimeout(r, 10));
  assert.deepEqual(JSON.parse(JSON.stringify(first.acts)), [['workspace.set', {field: 'name', text: 'Finance 2'}]]);
  assert.equal(store.m.size, 1, 'what is being saved is kept until the last write');
  const again = cardEnv({}, {ws_name: 'Finance 2', ws_description: 'Old'}, null, store);
  const tree = all(again.L.profileCard());
  assert.equal(tree.find(x => x.attrs['data-key'] === 'pf-description').attrs.value, 'New line');
  assert.match(textOf(again.L.profileCard()), /Your last Save did not finish/);
  assert.equal(again.acts.length, 0, 'nothing is sent by itself after the reload');
  await again.click('pf-save');
  await new Promise(r => setTimeout(r, 10));
  assert.deepEqual(JSON.parse(JSON.stringify(again.acts)), [['workspace.set', {field: 'description', text: 'New line'}]]);
  assert.equal(store.m.size, 0, 'a finished Save forgets it');
  // a Save that finished leaves nothing to bring back
  const done = cardEnv({}, {ws_name: 'Finance 2', ws_description: 'New line'}, null, store);
  assert.doesNotMatch(textOf(done.L.profileCard()), /did not finish/);
});

test('a pending clear says what is proposed in words, not empty quotes', () => {
  const {L} = cardEnv({service: 'relay', tags: ['a'], waiting: true, pending: '', pending_tags: []}, {ws_name: 'Finance', ws_description: ''});
  const text = textOf(L.profileCard());
  assert.match(text, /Proposed: remove the description/);
  assert.match(text, /Proposed: remove all tags/);
  assert.equal(text.includes('“”'), false);
  assert.equal(/Proposed tags: *$/.test(text), false);
});

// ORCH-6531: the × of a tag was a grey button of the browser, because no style knew its class
test('the tags and their remove buttons have a style in the master library', async () => {
  const {L, click} = cardEnv({icon: null, color: null, set_by: null}, {ws_name: '', ws_description: ''}, PROPOSAL);
  await click('pf-suggest');
  const x = all(L.profileCard()).find(e => e.attrs['data-lk'] === 'tag-del');
  assert.equal(x.attrs['aria-label'], 'Remove bills');
  const css = fs.readFileSync(path.join(__dirname, '../../../workspace/src/orch_ui/static/widgets.css'), 'utf8');
  for (const name of ['lk-tags', x.attrs.class || x.attrs.className || x.className]) assert.ok(css.includes('.' + name + '{'), name + ' has no style');
});
