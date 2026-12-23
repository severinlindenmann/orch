// This Mac on the Personal page (ORCH-4453, owner pick A): off with one Turn on, the code check (code A shown,
// code B typed), a wrong code, a Mac that changed, the switches as the second lock, Turn off.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const SRC = fs.readFileSync(path.join(__dirname, '..', 'src', 'orch_personal', 'web', 'personal.js'), 'utf8');
const FEATURES = ['status', 'screenshot', 'whats_open', 'open_url', 'open_file', 'files_read', 'files_get', 'files_put', 'clipboard', 'tell', 'control']
  .map(id => ({id, label: id === 'screenshot' ? 'Screenshot' : id === 'files_put' ? 'Put a file' : id, on: id !== 'files_put' && id !== 'control'}));
const MAC = {id: 'ph_aaaaaaaaaa', name: 'MacBook Pro von Anna', online: true, ticked: true, checked: false,
  fingerprint: '3F9A 7KQ2 M9XD PA4L N8WT CHRH 6RV2 JYAK', last_seen: '2026-12-20T09:58:00Z'};

function node(tag) {
  return {tag, className: '', children: [], attrs: {}, dataset: {}, hidden: false, textContent: '', on: {}, value: '',
    append(...k) { this.children.push(...k.filter(c => c != null)); },
    replaceChildren(...k) { this.children = k.filter(c => c != null); },
    setAttribute(n, v) { this.attrs[n] = v; }, addEventListener(t, f) { this.on[t] = f; }, firstChild: {},
    showModal() { this.open = true; }, focus() {}, prepend() {},
    get text() { return this.textContent + this.children.map(c => typeof c === 'string' ? c : c.text || '').join(' '); }};
}
const all = (n, ok, out = []) => { if (n && typeof n === 'object') { if (ok(n)) out.push(n); (n.children || []).forEach(c => all(c, ok, out)); } return out; };
const tick = () => new Promise(r => setTimeout(r, 20));

async function page(mac, {on = true, answer = () => ({result: {}}), latch = null} = {}) {
  const ids = {}, posts = [], timers = [], hooks = {};
  const document = {documentElement: {dataset: {prefix: ''}}, getElementById: id => ids[id] || (ids[id] = node(id)), createElement: node, activeElement: null};
  const parts = on ? [{part: 'mac', label: 'This Mac', uses: 'what your Mac allows'}] : [];
  const today = {parts, can_add: on ? [] : [{part: 'mac'}], needs_you: [], activity: [], ways: [], soon: [], later: []};
  const fetch = async (url, init) => {
    if (init && init.method === 'POST') {
      const body = JSON.parse(init.body);
      posts.push(body);
      const r = answer(body);
      return {ok: !r.error, status: r.error ? 409 : 200, json: async () => r};
    }
    if (latch && url.endsWith('/api/mac')) await latch();
    return {ok: true, status: 200, json: async () => (url.endsWith('/api/mac') ? structuredClone(mac) : today)};
  };
  const ctx = vm.createContext({document, fetch, addEventListener(t, f) { hooks[t] = f; }, location: {pathname: '/', hash: '#mac'},
    AbortSignal: {timeout: () => undefined}, Node: Object, window: {}, decodeURIComponent, setTimeout: (f, ms) => (ms >= 1000 ? timers.push(f) : setTimeout(f, ms)), clearTimeout() {}, Date, Math,
    matchMedia: () => ({matches: true})});
  vm.runInContext(SRC, ctx);
  await tick();
  return {view: ids.view, ids, posts, timers, hooks, ctx, document};
}
const base = extra => ({on: true, relay_switch: true, workspace_on: true, workspace: 'Pilatus', features: FEATURES, lately: [], code: null, macs: [], ...extra});

test('off: one Turn on, the switches shown but greyed, nothing sent', async () => {
  const {view, posts} = await page({on: false, macs: [], code: null, features: FEATURES}, {on: false});
  assert.match(view.text, /Helpers cannot reach your Mac/);
  const primary = all(view, n => n.tag === 'button' && /primary/.test(n.className));
  assert.deepEqual(primary.map(b => b.text.trim()), ['Turn on This Mac']);
  const sw = all(view, n => /\bswitch\b/.test(n.className) && n.tag === 'input');
  assert.equal(sw.length, 11);
  assert.ok(sw.every(s => s.disabled));
  assert.match(view.text, /Apply once This Mac is on/);
  assert.deepEqual(posts, []);
});

test('waiting: no Mac and the admin has not allowed it, both said in plain words', async () => {
  const {view} = await page(base({relay_switch: false}));
  assert.match(view.text, /No Mac is signed in yet/);
  assert.match(view.text, /tick Pilatus/);
  assert.match(view.text, /Your relay admin has not allowed it yet/);
  assert.match(view.text, /Not ready yet/);
  assert.doesNotMatch(view.text, /key|fingerprint|token|seal/i);
});

test('code check: code A shown, code B typed and sent, a wrong code spends the round', async () => {
  const until = Date.now() + 8 * 60000;
  let reply = {error: 'The code does not match. Nothing was changed. Start the check again on the Mac.'};
  const {view, ids, posts} = await page(base({macs: [MAC], code: {round: 'r1', mac: MAC.id, name: MAC.name, code_a: '482913', until_ms: until}}),
    {answer: () => reply});
  assert.match(view.text, /482 913/);
  assert.match(view.text, /Waiting for its check/);
  assert.match(view.text, /8 minutes left/);
  assert.match(view.text, /orch personal mac check <code>/);
  assert.doesNotMatch(view.text, /3F9A/);  // the four characters show only once the Mac is checked
  const input = all(view, n => n.id === 'mac-code')[0];
  const form = all(view, n => n.tag === 'form')[0];
  input.value = '12ab';
  await form.on.submit({preventDefault() {}});
  assert.deepEqual(posts, []);  // six digits first, nothing sent
  input.value = '057 246';
  await form.on.submit({preventDefault() {}});
  await tick();
  assert.deepEqual(posts.at(-1), {op: 'mac_code_b', args: {code: '057246'}});
  assert.ok(all(ids.view, n => /code-show is-spent/.test(n.className)).length === 1);
  assert.match(ids.view.text, /does not match/);
  assert.match(ids.view.text, /Show the new code/);
  reply = {result: {name: MAC.name, checked: true}};
});

test('ready: checked Macs with their four characters, the switch says no for this workspace', async () => {
  const mini = {...MAC, id: 'ph_bbbbbbbbbb', name: 'Mac mini Büro', online: false, checked: true, checked_at: 1765000000000, fingerprint: 'K2W8 AAAA'};
  const {view, posts} = await page(base({macs: [{...MAC, checked: true, checked_at: 1765700000000}, mini],
    lately: [{at: '2026-12-20T10:14:00Z', what: 'Screenshot', mac: MAC.name, ended: 'done', ticket: 't_x', ticket_key: 'ORCH-812'}]}),
  {answer: () => ({result: {}})});
  assert.match(view.text, /· 3F9A/);
  assert.match(view.text, /· K2W8/);
  assert.match(view.text, /Online/);
  assert.match(view.text, /Changes apply at once/);
  assert.match(view.text, /ORCH-812/);
  assert.match(view.text, /from This Mac/);
  const put = all(view, n => n.tag === 'input' && n.attrs['aria-label'] === 'Helpers may use Put a file')[0];
  assert.equal(put.checked, false);
  put.checked = true;
  await put.on.change();
  assert.deepEqual(posts.at(-1), {op: 'mac_feature', args: {feature: 'files_put', on: true}});
  const off = all(view, n => n.tag === 'button' && /danger/.test(n.className));
  assert.deepEqual(off.map(b => b.text.trim()), ['Turn off This Mac']);
  await off[0].on.click();
  assert.deepEqual(posts.at(-1), {op: 'remove', args: {part: 'mac'}});
});

test('a Mac that changed: a banner names it, its row says Needs a new check', async () => {
  const changed = {...MAC, checked: false, changed_ms: Date.now(), was: '3F9A 7KQ2', was_checked_at: 1765700000000, fingerprint: '8D41 XXXX'};
  const {view} = await page(base({macs: [changed]}));
  const banner = all(view, n => /banner error/.test(n.className))[0];
  assert.match(banner.text, /MacBook Pro von Anna needs a new check/);
  assert.match(banner.text, /it was 3F9A and now shows 8D41/);
  assert.match(view.text, /1 of 1 stopped/);
});

test('mouse and keyboard is off until the person turns it on; too many checks says when to try again', async () => {
  const {view, posts} = await page(base({macs: [MAC], check_wait_s: 125}));
  assert.match(view.text, /Too many key checks were started in the last hour/);
  assert.match(view.text, /Try again in 3 min/);
  assert.match(view.text, /Only in a session you allow, at most 15 minutes/);
  const sw = all(view, n => n.tag === 'input' && n.attrs['aria-label'] === 'Helpers may use control')[0];
  assert.equal(sw.checked, false);
  sw.checked = true;
  await sw.on.change();
  assert.deepEqual(posts.at(-1), {op: 'mac_feature', args: {feature: 'control', on: true}});
});

test('a code past its time goes, also while its field has the focus; before that typing is left alone', async () => {
  const code = {code_a: '482913', name: MAC.name, mac: MAC.id, until_ms: Date.now() + 250};
  const mac = base({macs: [MAC], code});
  const {view, timers, document} = await page(mac);
  assert.match(view.text, /482 913/);
  document.activeElement = {id: 'mac-code'};
  mac.code = null;  // the server no longer has the round
  timers.at(-1)(); await tick();
  assert.match(view.text, /482 913/);
  await new Promise(r => setTimeout(r, 300));
  timers.at(-1)(); await tick();
  assert.doesNotMatch(view.text, /482 913/);
});

test('a This Mac read that ends late does not draw over the page opened meanwhile', async () => {
  let open;
  const {view, hooks, ctx} = await page(base({macs: [MAC]}), {latch: () => new Promise(r => { open = r; })});
  ctx.location.hash = '#parts';
  await hooks.hashchange();
  open(); await tick();
  assert.doesNotMatch(view.text, /What helpers may do/);
});
