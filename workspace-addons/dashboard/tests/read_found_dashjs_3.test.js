'use strict';
// ORCH-5223: eight bugs found by reading the dashboard's browser code (third round), one test each.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const WEB = path.join(__dirname, '..', 'src', 'orch_dashboard', 'web');
const src = f => fs.readFileSync(path.join(WEB, f), 'utf8');
const flush = () => new Promise(r => setImmediate(r));

// ---- pages/chatfiles.js: links written in an answer
const {chfTextLinks, chfModel} = require(path.join(WEB, 'pages', 'chatfiles.js'));
test('chat files: a link with brackets in its path is listed whole, bare or with a title', () => {
  assert.equal(chfTextLinks('See https://en.wikipedia.org/wiki/Mercury_(planet) for it.')[0].url, 'https://en.wikipedia.org/wiki/Mercury_(planet)');
  assert.deepEqual(chfTextLinks('Read [Mercury](https://en.wikipedia.org/wiki/Mercury_(planet)).'), [{title:'Mercury', url:'https://en.wikipedia.org/wiki/Mercury_(planet)'}]);
  // a bare address inside brackets still ends at the bracket
  assert.equal(chfTextLinks('It is live (https://example.com/a).')[0].url, 'https://example.com/a');
});
test('chat files: a bold link does not keep the Markdown stars', () => {
  const A = 'm_aaaa000000000000a';
  const m = chfModel([{id:'m_1', chat:A, by:'helper', at:'2026-12-20T10:00:00Z', text:'Live at **https://example.com/newsletter**'}], null, A, 't_abcdef');
  assert.equal(m.links[0].url, 'https://example.com/newsletter');
});

// ---- pages/livebar.js: Search helpers in the bar's menu
test('live bar: Search helpers finds a group by one of its helpers, as the wall filter does', () => {
  const P = path.join(WEB, 'pages');
  class El {
    constructor(tag, a = {}, kids = []) { this.tag = tag; this.a = a; this.kids = kids.flat(9).filter(x => x != null && x !== false); this.dataset = {}; this.style = {setProperty() {}};
      for (const [k, v] of Object.entries(a)) if (k.startsWith('data-')) this.dataset[k.slice(5).replace(/-(\w)/g, (_, c) => c.toUpperCase())] = v; }
    all() { return [this, ...this.kids.filter(k => k instanceof El).flatMap(k => k.all())]; }
    text() { return this.kids.map(k => k instanceof El ? k.text() : String(k)).join(' '); }
    matches(s) { const m = /^\[data-([\w-]+)(?:="(.*)")?\]$/.exec(s); if (m) return this.a['data-' + m[1]] != null && (m[2] == null || this.a['data-' + m[1]] === m[2]); return s[0] === '.' && String(this.a.className || '').split(' ').includes(s.slice(1)); }
    querySelector(s) { return this.all().slice(1).find(e => e.matches(s)) || null; }
    querySelectorAll() { return []; }
    contains(x) { return this.all().includes(x); }
    closest(s) { return this.matches(s) ? this : null; }
    append() {} replaceWith(n) { host.el = n; } replaceChildren(...k) { this.kids = k.flat(9); } focus() {}
    getBoundingClientRect() { return {left:0, top:700, bottom:740}; } get offsetWidth() { return 0; } get offsetHeight() { return 0; } get scrollWidth() { return 0; } get clientWidth() { return 100; }
  }
  const host = {el:null, isConnected:true, append(n) { this.el = n; }}, on = {};
  const listen = (t, f) => (on[t] ||= []).push(f);
  const member = (id, key, title, extra) => ({id, key, title, status:'working', word:'Working', ...extra});
  const groups = [{id:'t_top', key:'ABC-1', title:'Website relaunch', members:[member('t_top', 'ABC-1', 'Website relaunch', {main:true}), member('t_sub', 'ABC-2', 'Contact form')]}];
  const list = groups[0].members.map(m => ({...m, kind:''}));
  const window = {LiveSessions:{list, groups, pins:[], ready:true, sync() {}}, matchMedia:() => ({matches:false}), addEventListener:listen, innerWidth:1200, innerHeight:800};
  const lg = require(path.join(P, 'livegroups.js'));
  const ctx = {window, state:{addons:[{name:'live', page:{live_session:true}}]}, array:x => x || [], addonLabel:() => 'Live', iconEl:() => null,
    h:(tag, a, ...k) => new El(tag, a || {}, k), liveFocusOn:() => true,
    liveBarRows:require(path.join(P, 'livesessions.js')).liveBarRows, liveGroupFold:lg.liveGroupFold, liveGroupMatch:lg.liveGroupMatch,
    document:{body:{dataset:{}}, activeElement:null, getElementById:() => null, querySelector:s => s.includes('keep') ? host : null, addEventListener:listen}};
  vm.runInNewContext(src('pages/livebar.js'), ctx);
  window.LiveBar.repaint();
  for (const f of on.click) f({target:host.el.querySelector('[data-lbar-list="helpers"]')});
  const input = new El('input', {'data-lbar-q':'1'}); host.el.kids.push(input);
  input.matches = s => s === '[data-lbar-q]';
  const search = q => { input.value = q; for (const f of on.input) f({target:input}); return host.el.querySelector('[data-lbar-rows]').text(); };
  assert.match(search('contact form'), /Website relaunch/);
  assert.match(search('no such helper'), /No helper matches/);
});

// ---- pages/livechat.js: pictures of the same page
test('live chat: no picture is lost when two have the same name and width', () => {
  const C = {};
  vm.runInNewContext(src('pages/livechat.js') + ';Object.assign(out, {livePicGroups});', {out:C});
  const pics = ['home-1280.png', 'home-1280.jpg', 'home-390.png'].map(name => ({name, src:name}));
  const {sets, rest} = C.livePicGroups(pics);
  const shown = [...sets.flatMap(s => s.sets.flatMap(x => [x.src, x.before, x.after])), ...rest.map(p => p.src)].filter(Boolean).sort();
  assert.deepEqual(shown, ['home-1280.jpg', 'home-1280.png', 'home-390.png']);
});

// ---- pages/home.js: the first sentence of a long question
test('Home: a question is not cut after "e.g." or "i.e."', () => {
  const c = vm.createContext({window:{}, document:{}});
  vm.runInContext(src('pages/home.js') + '\n;this.shortQuestion = shortQuestion;', c);
  const q = 'Which file type, e.g. PDF or Word, should the report use?';
  assert.equal(c.shortQuestion(q), q);
  assert.equal(c.shortQuestion('Send it weekly (i.e. on Mondays)? I can also send it daily.'), 'Send it weekly (i.e. on Mondays)?');
  // ORCH-6418: never the middle of a quote ("Studio and your helper answered ...: "Which colour comes next?")
  assert.equal(c.shortQuestion('Studio and your helper answered each other without you: "Which colour comes next? (Studio 3)" Go on: a helper reads it.'), 'Studio and your helper answered each other without you');
  assert.equal(c.shortQuestion('"Blue? Or red?" is what they ask. Which one?'), '"Blue? Or red?"');
  assert.equal(c.shortQuestion('Use "Blue" for the title? It is shorter.'), 'Use "Blue" for the title?');
  assert.equal(c.shortQuestion('Use the big one. Or the small one?'), 'Use the big one.');  // a real sentence end still cuts
});

// ---- pages/renew.js: the sign-in link, copied instead of opened
test('Renew: after Copy link there is a place to paste the code', async () => {
  const node = tag => ({tag, children:[], dataset:{}, attrs:{}, listeners:{}, value:'', open:false,
    append(...x) { this.children.push(...x.filter(v => v != null)); }, replaceChildren(...x) { this.children = x.filter(v => v != null); },
    setAttribute(k, v) { this.attrs[k] = String(v); }, addEventListener(t, f) { (this.listeners[t] ||= []).push(f); },
    focus() {}, click() { (this.listeners.click || []).forEach(f => f({})); }, showModal() { this.open = true; }, get firstChild() { return this.children[0]; }});
  const h = (tag, attrs = {}, ...kids) => { const n = node(tag); Object.assign(n.attrs, attrs); n.append(...kids.flat()); return n; };
  const button = (text, cls, click) => { const b = node('button'); b.textContent = text; b.addEventListener('click', click); return b; };
  let d;
  const timers = [], copied = [];
  const dialog = () => { d = node('dialog'); const actions = node('div'); actions.append(button('Cancel', '', () => {})); return {d, actions}; };
  const c = vm.createContext({h, button, dialog, snapshot:false, setTimeout:f => timers.push(f), clearTimeout() {},
    fetch:async () => ({status:200, json:async () => ({renew_result:{state:'link', link:'https://x.test/l'}})}),
    window:{UI:{copy:v => copied.push(v)}}});
  vm.runInContext(src('pages/renew.js'), c);
  c.renewLogin({name:'claude', label:'Claude Code'});
  await flush(); await flush();
  const all = (n, f) => typeof n !== 'object' ? [] : [...(f(n) ? [n] : []), ...n.children.flatMap(k => all(k, f))];
  all(d, n => n.textContent === 'Copy link')[0].click();
  assert.deepEqual(copied, ['https://x.test/l']);
  await timers.shift()(); await flush();   // the next look at the sign-in must not draw the link again over the field
  assert.equal(all(d, n => n.tag === 'input').length, 1, 'a field for the code');
});

// ---- pages/ticket.js
const h = (tag, attrs = {}, ...children) => { const n = {tag, attrs, children:children.flat(Infinity).filter(x => x != null && x !== false), dataset:{}, classList:{add() {}}, listeners:{}}; n.append = (...c) => n.children.push(...c); n.addEventListener = (k, f) => { n.listeners[k] = f; }; n.setAttribute = (k, v) => { attrs[k] = v; }; return n; };
const nodes = n => n && typeof n === 'object' ? [n, ...(n.children || []).flatMap(nodes)] : [];
function ticketCtx(extra = {}) {
  const c = {addEventListener() {}, setTimeout, document:{addEventListener() {}, querySelector:() => null}, h, name:v => String(v ?? ''), array:v => Array.isArray(v) ? v : [], iconEl:n => n, clean:v => String(v ?? ''),
    window:{DashHelpers:require(path.join(WEB, 'helpers.js')), orch:{toast() {}}}, snapshot:false, route:() => ({kind:'ticket', id:'t_one'}), state:{}, render() {}, ticketTabs:new Map(), URL, TextDecoder, locks:new Set(), ...extra};
  vm.createContext(c); vm.runInContext(src('pages/ticket.js'), c); return c;
}
test('ticket: the next task typed while the first is being added stays in the box', async () => {
  let answer;
  const input = h('input', {}); input.value = ''; input.focus = () => {};
  const c = ticketCtx({act:() => new Promise(r => { answer = r; }), el:tag => tag === 'input' ? input : h(tag, {}), button:l => h('button', {}, l)});
  const form = c.addTaskRow({id:'t_one'}, 'tasks');
  const add = () => form.listeners.submit({preventDefault() {}});
  input.value = 'Call the printer';
  let done = add();
  input.value = 'Order paper';
  answer({ok:true}); await done;
  assert.equal(input.value, 'Order paper');
  done = add(); answer({ok:true}); await done;   // nothing typed meanwhile: the box is emptied as before
  assert.equal(input.value, '');
});
test('ticket: tasks typed quickly with Enter stay tasks of their own, in order; a refused one comes back (ORCH-6547)', async () => {
  const sent = [], answers = [], said = [], input = h('input', {}); input.value = ''; input.focus = () => {};
  const c = ticketCtx({act:(op, args) => { sent.push(args.text); return new Promise(r => answers.push(r)); }, el:tag => tag === 'input' ? input : h(tag, {}), button:l => h('button', {}, l)});
  c.window.orch.toast = text => said.push(text);
  const form = c.addTaskRow({id:'t_one'}, 'tasks');
  const enter = async text => { input.value += text; form.listeners.submit({preventDefault() {}}); await flush(); };
  const answer = async r => { answers.shift()?.(r); await flush(); };
  await enter('eins'); await enter('zwei'); await enter('drei');
  assert.equal(input.value, '', 'the box is free for the next words');
  assert.deepEqual(sent, ['eins'], 'one at a time, so the order stays');
  await answer({ok:true}); await answer({ok:true}); await answer({ok:true});
  assert.deepEqual(sent, ['eins', 'zwei', 'drei']);
  await enter('vier'); await enter('');
  assert.ok(!said.includes('Type the task first.'), 'a double click on Add is no empty task');
  input.value = 'fuenf';
  await answer({ok:false, text:'The ticket is closed.'});
  assert.equal(input.value, 'vier fuenf');
  assert.ok(said.includes('The ticket is closed.'));
  input.value = ''; await enter('');
  assert.ok(said.includes('Type the task first.'));
});
test("ticket: a search typed on one ticket's Files tab does not filter another ticket's files", () => {
  const c = ticketCtx({ticketOf:() => null, fetch:() => new Promise(() => {})});
  const file = n => ({name:n, size:10, mtime:'2026-12-01T09:00:00Z'});
  vm.runInContext("artifactData.set('t_one', {at:Date.now(), data:{files:[]}})", c);
  c.artifactData = vm.runInContext('artifactData', c);
  c.artifactData.set('t_one', {at:Date.now(), data:{files:[file('invoice.md'), file('notes.md')]}});
  c.artifactData.set('t_two', {at:Date.now(), data:{files:[file('report.md')]}});
  const rows = id => nodes(h('div', {}, c.artifactsPanel({id, status:'active'}))).filter(x => x.attrs.className === 'files-row').length;
  assert.equal(rows('t_one'), 2);
  vm.runInContext("filesUI.q = 'invoice'", c);   // typed in the search box of ticket one
  assert.equal(rows('t_one'), 1);                // the search stays while that ticket is drawn again
  assert.equal(rows('t_two'), 1);                // and another ticket shows its own files
});
