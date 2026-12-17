// Send to Inbox on Personal > Mail (ORCH-4006, owner's card q2): a button next to Use in a ticket with the
// attachment note before the click; after it 'In your Inbox · Open the Inbox · Undo' instead of the button.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const SRC = fs.readFileSync(path.join(__dirname, '..', 'src', 'orch_personal', 'web', 'personal.js'), 'utf8');

function node(tag) {
  return {tag, className: '', children: [], attrs: {}, dataset: {}, hidden: false, textContent: '', on: {},
    append(...k) { this.children.push(...k.filter(c => c != null)); },
    replaceChildren(...k) { this.children = k.filter(c => c != null); },
    setAttribute(n, v) { this.attrs[n] = v; }, addEventListener(t, f) { this.on[t] = f; }, firstChild: {},
    showModal() { this.open = true; }, focus() {}, querySelector() { return null; }, scrollIntoView() {},
    get text() { return this.textContent + this.children.map(c => typeof c === 'string' ? c : c.text || '').join(' '); }};
}
const all = (n, ok, out = []) => { if (n && typeof n === 'object') { if (ok(n)) out.push(n); (n.children || []).forEach(c => all(c, ok, out)); } return out; };
const btn = (view, label) => all(view, n => n.tag === 'button' && n.text.trim() === label)[0];

const MAIL = {id: 'outlook~m1', title: 'Rückfrage zur Offerte', subject: 'Rückfrage zur Offerte', source: 'Outlook (work)',
  when: '2026-12-15T17:03:00Z', from: 'Petra Zingg', to: ['me@example.ch'], cc: [], text: 'Guten Tag', link: null,
  drafts: [], tickets_using: [], keys: {}};
const ROW = {id: 'outlook~m1', subject: MAIL.subject, from: MAIL.from, source: MAIL.source, when: MAIL.when};

async function mailPage(inInbox, prefix = '/addon/personal') {
  const ids = {}, posts = [];
  let held = inInbox;
  const document = {documentElement: {dataset: {prefix}}, getElementById: id => ids[id] || (ids[id] = node(id)), createElement: node,
    querySelector: () => null, activeElement: null};
  const fetch = async (url, init) => {
    if (init && init.method === 'POST') {
      const b = JSON.parse(init.body); posts.push(b);
      if (b.op === 'to_inbox') held = true;
      if (b.op === 'to_inbox_undo') held = false;
      return {ok: true, status: 200, json: async () => ({})};
    }
    const u = String(url);
    const body = u.includes('/one') ? {...MAIL, in_inbox: held}
      : u.includes('/api/mail') ? {need: {items: [{...ROW}], cut: false}, recent: [{...ROW}], in_inbox: held ? [ROW.id] : [], checked: null, report: [{ok: true}],
        sources: [{way: 'outlook', name: 'Outlook (work)', on: true, status: 'works', helpers: false, accounts: [], drafts_on_source: true}],
        ready: [], drafts: [], read: 'attached', write: 'add', keys: {}, no_send: 'Nothing is sent.'}
      : {parts: [{part: 'mail', label: 'Mail', state: 'ok'}], can_add: [], needs_you: [], activity: [], ways: [], soon: [], later: []};
    return {ok: true, status: 200, json: async () => body};
  };
  const ctx = vm.createContext({document, fetch, addEventListener() {}, location: {pathname: prefix + '/', hash: '#mail/outlook~m1'},
    AbortSignal: {timeout: () => undefined}, Node: Object, window: {}, decodeURIComponent, encodeURIComponent, matchMedia: () => ({matches: true}),
    setTimeout, clearTimeout, requestAnimationFrame: f => f()});
  vm.runInContext(SRC, ctx);
  await new Promise(r => setTimeout(r, 30));
  return {ids, posts};
}

test('a mail not yet sent: Send to Inbox next to Use in a ticket, the attachment note before the click', async () => {
  const {ids, posts} = await mailPage(false);
  const view = ids.view;
  const send = btn(view, 'Send to Inbox');
  assert.ok(send, view.text.slice(0, 400));
  assert.match(send.className, /btn outline/);
  assert.ok(btn(view, 'Use in a ticket'));
  assert.match(view.text, /without attachments, until you put it on a ticket\. The mail stays as it is\./);
  assert.doesNotMatch(view.text, /In your Inbox/);
  await send.on.click();
  await new Promise(r => setTimeout(r, 30));
  assert.deepEqual(posts.map(p => [p.op, p.args?.id ?? p.id]), [['to_inbox', 'outlook~m1']]);
});

test('a mail in the Inbox: In your Inbox, Open the Inbox, Undo; no second Send to Inbox', async () => {
  const {ids, posts} = await mailPage(true);
  const view = ids.view;
  assert.equal(btn(view, 'Send to Inbox'), undefined);
  const status = all(view, n => n.attrs.role === 'status' && /In your Inbox/.test(n.text))[0];
  assert.ok(status, 'a status line says In your Inbox');
  const open = all(status, n => n.tag === 'a')[0];
  assert.equal(open.href, '/#inbox');
  assert.equal(open.target, '_top');
  assert.match(view.text, /No helper reads it until you put it on a ticket/);
  assert.match(view.text, /Waiting in your Inbox\. Not on a ticket yet\./);
  assert.match(view.text, /in your Inbox/);  // the row in the list
  await btn(view, 'Undo').on.click();
  await new Promise(r => setTimeout(r, 30));
  assert.deepEqual(posts.map(p => [p.op, p.args?.id ?? p.id]), [['to_inbox_undo', 'outlook~m1']]);
});

test('opened alone (no dashboard around it): no Open the Inbox link, Undo stays', async () => {
  const {ids} = await mailPage(true, '');
  const status = all(ids.view, n => n.attrs.role === 'status')[0];
  assert.equal(all(status, n => n.tag === 'a').length, 0);
  assert.ok(btn(ids.view, 'Undo'));
});
