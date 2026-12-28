// Renew from the warning (ORCH-46): the button a warning row gets, and the window's steps.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const SRC = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/renew.js'), 'utf8');

// A tiny DOM: enough for buttons, a dialog and text.
function node(tag) {
  const n = {tag, children:[], dataset:{}, attrs:{}, listeners:{}, hidden:false, disabled:false, value:'', open:false, className:'',
    append(...c) { this.children.push(...c.filter(x => x != null)); }, replaceChildren(...c) { this.children = c.filter(x => x != null); },
    setAttribute(k, v) { this.attrs[k] = String(v); }, addEventListener(t, f) { (this.listeners[t] ||= []).push(f); },
    focus() {}, click() { (this.listeners.click || []).forEach(f => f({})); },
    showModal() { this.open = true; }, get firstChild() { return this.children[0]; },
    get text() { return [this.textContent || '', ...this.children.map(c => typeof c === 'string' ? c : c.text)].join(''); }};
  return n;
}
function context(answers, status = () => 200) {
  const calls = [];
  const h = (tag, attrs = {}, ...kids) => { const n = node(tag); for (const [k, v] of Object.entries(attrs)) { if (k === 'className' || k === 'hidden') n[k] = v; else n.attrs[k] = v; } n.append(...kids.flat().map(k => typeof k === 'string' ? Object.assign(node('#text'), {textContent:k}) : k)); return n; };
  const button = (text, cls, click) => { const b = node('button'); b.textContent = text; b.className = 'btn ' + cls; b.addEventListener('click', click); return b; };
  const dialogs = [];
  const dialog = (title, cls) => { const d = node('dialog'); d.title = title; d.className = cls; const actions = node('div'); actions.append(button('Cancel', 'ghost', () => { d.open = false; (d.listeners.close || []).forEach(f => f()); })); dialogs.push(d); return {d, actions}; };
  const fetch = async (url, opts) => {
    const body = JSON.parse(opts.body);
    calls.push(body);
    const a = answers(body), code = status(body);
    return {status:code, json:async () => ({renew_result:a}), text:async () => code === 200 ? '' : String(a)};
  };
  const c = vm.createContext({h, button, dialog, fetch, snapshot:false, setTimeout:(f) => 0, clearTimeout() {},
    window:{DashHelpers:require('../src/orch_dashboard/web/helpers.js'), orch:{close:d => { d.open = false; (d.listeners.close || []).forEach(f => f()); }}, UI:{stamp:v => 'on ' + v.slice(0, 10)}}, JSON});
  vm.runInContext(SRC, c);
  return {c, calls, dialogs};
}
const flush = () => new Promise(r => setImmediate(r));

test('a row gets Renew, Replace or nothing', () => {
  const {c} = context(() => ({state:'none'}));
  const renew = c.renewButton({name:'claude', label:'Claude Code', renew:true});
  assert.equal(renew.textContent, 'Renew');
  assert.equal(renew.dataset.renew, 'claude');
  assert.match(renew.className, /primary sm/);
  assert.match(c.renewButton({name:'claude', label:'Claude Code', renew:true}, {quiet:true}).className, /ghost sm/);
  const replace = c.renewButton({name:'payments', label:'Payments key', key:'PAY'});
  assert.equal(replace.textContent, 'Replace');
  assert.equal(c.renewButton({name:'gh', label:'GitHub'}), null);  // the row keeps its own Check again
  assert.equal(c.renewButton(null), null);
  c.snapshot = true;
  assert.equal(c.renewButton({name:'claude', label:'Claude Code', renew:true}), null);  // a shared copy: no clicks
});

test('ORCH-6586: who may not renew reads who can, in place of the button; the owner sees the button', () => {
  const {c} = context(() => ({state:'none'}));
  const login = {name:'claude', label:'Claude Code', renew:true};
  c.window.orchLogin = {may:() => true};
  assert.equal(c.renewButton(login).textContent, 'Renew');
  c.window.orchLogin = {may:op => op !== 'logins.renew'};
  const says = (item, o) => c.renewButton(item, o)?.text;
  assert.equal(c.renewButton(login).tag, 'p');
  assert.equal(says(login), 'Ask the owner to sign in again.');
  assert.equal(says({name:'pay', label:'Payments key', key:'PAY'}), 'Ask the owner to replace the key.');
  assert.equal(c.signInAction({name:'x', label:'X', state:'renew'}, 'k').text, 'Ask the owner to sign in again.', 'no link to a page that refuses');
  assert.equal(c.renewButton(login, {quiet:true}).tag, 'button', 'a login that works says nothing');
  assert.equal(c.renewButton({name:'gh', label:'GitHub'}), null);
});

test('Renew starts the sign-in, shows its link, passes a code and says when it is done', async () => {
  let state = 'link';
  const {c, calls, dialogs} = context(b => b.op === 'logins.code' ? (state = 'done', {state:'checking'})
    : b.op === 'logins.status' ? (state === 'done' ? {state:'done', ends_at:'2026-12-17T00:00:00Z', went_on:['A-1']} : {state:'link', link:'https://claude.com/x'})
    : {state:'link', link:'https://claude.com/x'});
  c.renewButton({name:'claude', label:'Claude Code', renew:true}).click();
  await flush();
  const d = dialogs[0];
  assert.equal(d.title, 'Renew the Claude Code login');
  assert.equal(d.className, 'dialog ui-bottom-close');  // one way out: Cancel or Done, no second × Close
  assert.match(d.text, /orch never sees or keeps your password/);
  const find = (n, t) => n.tag === t.tag && (!t.text || n.text === t.text) ? n : n.children.map(k => typeof k === 'object' && find(k, t)).find(Boolean);
  const open = find(d, {tag:'a', text:'Open the sign-in page'});
  assert.equal(open.attrs.href, 'https://claude.com/x');
  assert.equal(open.attrs.target, '_blank');
  (open.listeners.click || []).forEach(f => f());
  assert.match(d.text, /Does the page show a code\? Paste it here\./);
  const input = find(d, {tag:'input'});
  input.value = 'code-123';
  find(d, {tag:'button', text:'Continue'}).click();
  await flush();
  assert.deepEqual(calls.find(x => x.op === 'logins.code').args, {name:'claude', value:'code-123'});
  assert.equal(input.value, '');  // nothing kept in the page
  await c.renewCall('logins.status', {name:'claude'});
  assert.equal(c.renewDoneText({label:'Claude Code'}, {state:'done', ends_at:'2026-12-17T00:00:00Z', went_on:['A-1']}),
    'Claude Code login renewed. Good until on 2026-12-17. Helpers go on with 1 ticket.');
  calls.length = 0;
  find(d, {tag:'button', text:'Cancel'}).click();  // closing the window ends the sign-in
  await flush();
  assert.deepEqual(calls.map(x => x.op), ['logins.cancel']);
});

test('Replace sends the key once and never keeps it', async () => {
  const {c, calls, dialogs} = context(() => ({state:'works', went_on:[]}));
  c.renewButton({name:'payments', label:'Payments key', key:'PAY'}).click();
  const d = dialogs[0];
  assert.equal(d.title, 'Replace the Payments key');
  assert.equal(d.className, 'dialog ui-bottom-close');
  const find = (n, t) => n.tag === t.tag && (!t.text || n.text === t.text) ? n : n.children.map(k => typeof k === 'object' && find(k, t)).find(Boolean);
  const input = find(d, {tag:'input'});
  assert.equal(input.attrs.type, 'password');
  input.value = 'new-key-value';
  find(d, {tag:'button', text:'Save key'}).click();
  await flush();
  assert.deepEqual(calls[0], {op:'logins.replace', args:{name:'payments', value:'new-key-value'}});
  assert.equal(input.value, '');
  assert.match(d.text, /Payments key replaced\./);
});

test('a code the tool did not take brings the code field back with one plain line', async () => {
  const seq = [{state:'checking', link:'https://claude.com/x'}, {state:'link', link:'https://claude.com/x', again:true}];
  const {c, dialogs} = context(b => b.op === 'logins.status' ? (seq.length ? seq.shift() : {state:'link', link:'https://claude.com/x', again:true})
    : b.op === 'logins.code' ? {state:'link', link:'https://claude.com/x', again:true} : {state:'link', link:'https://claude.com/x'});
  c.renewButton({name:'claude', label:'Claude Code', renew:true}).click();
  await flush();
  const d = dialogs[0];
  const find = (n, t) => n.tag === t.tag && (!t.text || n.text === t.text) ? n : n.children.map(k => typeof k === 'object' && find(k, t)).find(Boolean);
  (find(d, {tag:'a', text:'Open the sign-in page'}).listeners.click || []).forEach(f => f());
  find(d, {tag:'input'}).value = 'half';
  find(d, {tag:'button', text:'Continue'}).click();
  await flush();
  assert.match(d.text, /Checking the login/);
  // the stale 'again' in the code answer is ignored; it counts only after the tool took the new code
  await c.renewCall('logins.status', {name:'claude'});
  assert.doesNotMatch(d.text, /not taken/);
});

const CHECK = {name:'db-dev', label:'Databricks dev', kind:'login', state:'unreachable', approve:'new',
  runs:'databricks current-user me --profile dev', hash:'0123456789abcdef0123456789abcdef'};

test('a check file that waits for the person gets Allow, never Renew; a broken one or a shared copy gets none', () => {
  const {c} = context(() => ({}));
  const b = c.renewButton(CHECK);
  assert.equal(b.textContent, 'Allow');
  assert.equal(b.dataset.approve, 'db-dev');
  assert.equal(b.attrs['aria-label'], 'Allow the Databricks dev check');
  assert.match(b.className, /primary sm/);
  assert.equal(c.renewButton({...CHECK, approve:'broken', runs:undefined, hash:undefined}), null);
  assert.equal(c.renewButton({...CHECK, hash:'not-a-hash'}), null);  // nothing to send back: no button
  c.snapshot = true;
  assert.equal(c.renewButton(CHECK), null);
});

test('Allow shows what the check runs, then sends the CLI\'s own approve with the hash shown', async () => {
  const {c, calls, dialogs} = context(() => ({}));
  c.renewButton(CHECK).click();
  const d = dialogs[0];
  assert.equal(d.title, 'Allow the Databricks dev check?');
  assert.equal(d.className, 'dialog ui-bottom-close');
  assert.match(d.text, /This check is new in this workspace\./);
  assert.match(d.text, /orch runs this to see whether it works: databricks current-user me --profile dev/);
  assert.match(d.text, /If the check file changes, it waits for you again\./);
  const find = (n, t) => n.tag === t.tag && (!t.text || n.text === t.text) ? n : n.children.map(k => typeof k === 'object' && find(k, t)).find(Boolean);
  assert.equal(calls.length, 0);  // opening the window changes nothing
  find(d, {tag:'button', text:'Allow'}).click();
  await flush();
  assert.deepEqual(calls, [{op:'checks.approve', args:{name:'db-dev', hash:CHECK.hash}}]);
  assert.match(d.text, /Allowed\. orch checks Databricks dev from now on\./);
  find(d, {tag:'button', text:'Done'}).click();
  assert.equal(d.open, false);
});

test('a check file that changed after the page showed it is not allowed and the rows are read again', async () => {
  const {c, calls, dialogs} = context(b => b.op === 'checks.approve' ? 'db-dev changed since you looked at it; nothing approved.' : {},
    b => b.op === 'checks.approve' ? 400 : 200);
  c.renewButton({...CHECK, approve:'changed'}).click();
  const d = dialogs[0];
  assert.match(d.text, /This check changed since you last allowed it\./);
  const find = (n, t) => n.tag === t.tag && (!t.text || n.text === t.text) ? n : n.children.map(k => typeof k === 'object' && find(k, t)).find(Boolean);
  find(d, {tag:'button', text:'Allow'}).click();
  await flush();
  assert.match(d.text, /The check changed after this page showed it\. Nothing was allowed\. Open Allow again/);
  assert.deepEqual(calls.map(x => x.op), ['checks.approve', 'logins.check']);
  assert.ok(find(d, {tag:'button', text:'Close'}));
});

// ORCH-3732: wherever the helper tool is not signed in, one sentence and one Sign in: outlined (never the page's filled
// button), opening orch's own sign-in window; #sign-in (Usage's button) opens the same window on Home.
const NEVER = {name:'codex', label:'Codex', kind:'login', state:'renew', worked:false, helper:'codex', chosen:true, renew:true, sign_in:'codex login'};
test('ORCH-3732: Sign in is outlined and opens the sign-in window; a tool orch cannot start goes to Settings', async () => {
  const {c, calls, dialogs} = context(() => ({state:'link', link:'https://auth.openai.com/oauth/authorize?x=1'}));
  const b = c.signInAction(NEVER, 'k');
  assert.equal(b.textContent, 'Sign in');
  assert.match(b.className, /outline sm/);
  assert.equal(b.attrs['aria-label'], 'Sign in to Codex');
  b.click();
  await flush();
  assert.equal(dialogs[0].title, 'Sign in to Codex');
  assert.deepEqual(calls[0], {op:'logins.renew', args:{name:'codex'}});
  const link = c.signInAction({...NEVER, renew:false}, 'k2');
  assert.equal(link.tag, 'a'); assert.equal(link.attrs.href, '#settings/helper'); assert.equal(link.text, 'Sign in');
  assert.equal(link.attrs['data-key'], 'k2-sign-in', 'never the row\'s own key (two elements with one key)');
  c.snapshot = true;
  assert.equal(c.signInAction(NEVER, 'k'), null);
});
test('ORCH-3732: the notice says the one sentence with Sign in, never a terminal; nothing when signed in', () => {
  const {c} = context(() => ({state:'none'}));
  const n = c.signInNotice({items:[NEVER]}, 'chat-sign-in');
  assert.equal(n.text, 'Your helper is not signed in yet. Helpers start no new work until you sign in.Sign in');
  assert.doesNotMatch(n.text, /terminal|codex login/i);
  assert.equal(n.attrs['data-key'], 'chat-sign-in');
  assert.equal(c.signInNotice({items:[{...NEVER, state:'works'}]}, 'x'), null);
  assert.equal(c.signInNotice({items:[{...NEVER, chosen:false}]}, 'x'), null, 'a tool not used here never blocks');
});
test('ORCH-3732: #sign-in lands on Home with the keyboard on Sign in; it never starts a sign-in by itself', async () => {
  const {c, calls, dialogs} = context(() => ({state:'link', link:'https://auth.openai.com/x'}));
  let rendered = 0, focused = '', asked = '';
  const btn = {focus() { focused = 'yes'; }, scrollIntoView() {}};
  Object.assign(c, {location:{hash:'#sign-in'}, history:{replaceState:(a, b, h) => { c.location.hash = h; }}, render:() => { rendered++; },
    state:{logins:{items:[NEVER]}}, setTimeout:f => { f(); return 0; }, CSS:{escape:x => x},
    document:{querySelector:sel => { asked = sel; return btn; }}});
  vm.runInContext('signInRoute()', c);
  await flush();
  assert.equal(c.location.hash, '#home');
  assert.equal(rendered, 1);
  assert.equal(asked, ':is(button, a):is([data-key="login-stopped-codex"], [data-key="login-stopped-codex-sign-in"])');
  assert.equal(focused, 'yes');
  assert.equal(dialogs.length, 0, 'no window and no sign-in without the person pressing Sign in');
  assert.deepEqual(calls, []);
  vm.runInContext('signInRoute()', c);
  assert.equal(rendered, 1, 'once per #sign-in');
});

test('ORCH-6531: a sign-in that failed still has Cancel beside Try again', async () => {
  const {c, dialogs} = context(() => ({state:'failed'}), b => b.op === 'logins.renew' ? 400 : 200);
  c.renewButton({name:'claude', label:'Claude Code', renew:true}).click();
  await flush();
  const buttons = n => n.tag === 'button' ? [n] : n.children.flatMap(k => typeof k === 'object' ? buttons(k) : []);
  const row = buttons(dialogs[0]);
  assert.deepEqual(row.map(b => b.textContent), ['Cancel', 'Try again']);
  row[0].click();
  assert.equal(dialogs[0].open, false);
});
