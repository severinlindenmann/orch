// The real shell (app.js) and ticket page on a small DOM double: a poll that changes only the ticket's own fields
// (work, status, ...) must reach the open ticket page without navigation or reload.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const WEB = path.join(__dirname, '../src/orch_dashboard/web');
const read = f => fs.readFileSync(path.join(WEB, f), 'utf8');
const helpers = require('../src/orch_dashboard/web/helpers.js');
const HTML_SET = [];  // every markup string the page hands to innerHTML (only the kit's own icons may go there)

function dom() {
  class Node {
    constructor() { this.parentNode = null; this.childNodes = []; }
    remove() { if (this.parentNode) { const kids = this.parentNode.childNodes; kids.splice(kids.indexOf(this), 1); this.parentNode = null; } }
    get isConnected() { let n = this; while (n.parentNode) n = n.parentNode; return n === doc.body; }
  }
  class Text extends Node {
    constructor(data) { super(); this.nodeType = 3; this.nodeName = '#text'; this.data = String(data); }
    get textContent() { return this.data; }
  }
  const selector = sel => sel.split(',').map(s => {
    const c = /^\s*\.([a-z0-9_-]+)\s*$/i.exec(s);  // .class (the page also asks for .sidebar and .dragging)
    if (c) return n => n.nodeType === 1 && String(n.className || '').split(/\s+/).includes(c[1]);
    const m = /^\s*([a-z0-9]*)(?:\[([a-z-]+)(?:="([^"]*)")?\])?\s*$/i.exec(s);
    if (!m) return () => false;  // a selector this fake does not know matches nothing, never throws
    return n => n.nodeType === 1 && (!m[1] || n.tagName === m[1].toUpperCase()) && (!m[2] || (n.hasAttribute(m[2]) && (m[3] === undefined || n.getAttribute(m[2]) === m[3])));
  });
  class El extends Node {
    constructor(tag, type = 1) {
      super();
      this.nodeType = type; this.tagName = this.nodeName = String(tag).toUpperCase(); this.attrs = new Map();
      const attr = k => 'data-' + k.replace(/[A-Z]/g, c => '-' + c.toLowerCase());
      this.dataset = new Proxy({}, {
        get:(_, k) => typeof k === 'string' && this.attrs.has(attr(k)) ? this.attrs.get(attr(k)) : undefined,
        set:(_, k, v) => { this.attrs.set(attr(k), String(v)); return true; },
      });
      this.classList = {add:(...c) => { this.className = [...new Set([...this.className.split(' '), ...c])].filter(Boolean).join(' '); }, remove:(...c) => { this.className = this.className.split(' ').filter(x => !c.includes(x)).join(' '); }, contains:c => this.className.split(' ').includes(c)};
    }
    get attributes() { return [...this.attrs].map(([name, value]) => ({name, value})); }
    getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null; }
    setAttribute(k, v) { this.attrs.set(k, String(v)); }
    hasAttribute(k) { return this.attrs.has(k); }
    removeAttribute(k) { this.attrs.delete(k); }
    get className() { return this.getAttribute('class') || ''; }
    set className(v) { this.setAttribute('class', v); }
    get id() { return this.getAttribute('id') || ''; }
    set id(v) { this.setAttribute('id', v); }
    get hidden() { return this.hasAttribute('hidden'); }
    set hidden(v) { if (v) this.setAttribute('hidden', ''); else this.removeAttribute('hidden'); }
    get disabled() { return this.hasAttribute('disabled'); }
    set disabled(v) { if (v) this.setAttribute('disabled', ''); else this.removeAttribute('disabled'); }
    set innerHTML(v) { HTML_SET.push(String(v)); this.childNodes.forEach(n => { n.parentNode = null; }); this.childNodes = []; }
    get textContent() { return this.childNodes.map(n => n.textContent).join(''); }
    set textContent(v) { this.replaceChildren(new Text(v)); }
    insertBefore(node, ref) {
      if (node.nodeType === 11) { for (const c of [...node.childNodes]) this.insertBefore(c, ref); return node; }
      node.remove(); node.parentNode = this;
      const at = ref ? this.childNodes.indexOf(ref) : -1;
      if (at < 0) this.childNodes.push(node); else this.childNodes.splice(at, 0, node);
      return node;
    }
    appendChild(node) { return this.insertBefore(node, null); }
    append(...kids) { for (const k of kids) this.appendChild(typeof k === 'string' ? new Text(k) : k); }
    replaceChildren(...kids) { this.childNodes.forEach(n => { n.parentNode = null; }); this.childNodes = []; this.append(...kids); }
    addEventListener() {}
    focus() {}
    contains(n) { while (n) { if (n === this) return true; n = n.parentNode; } return false; }
    matches(sel) { return selector(sel).some(f => f(this)); }
    closest(sel) { let n = this; while (n && n.nodeType === 1) { if (n.matches(sel)) return n; n = n.parentNode; } return null; }
    querySelectorAll(sel) { const fs = selector(sel), out = []; const walk = n => { for (const c of n.childNodes) { if (fs.some(f => f(c))) out.push(c); walk(c); } }; walk(this); return out; }
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  }
  const doc = {body:new El('body'), activeElement:null, visibilityState:'visible', addEventListener() {},
    createElement:t => new El(t), createElementNS:(_, t) => new El(t), createTextNode:t => new Text(t), createDocumentFragment:() => new El('#document-fragment', 11)};
  for (const id of ['content', 'side-nav', 'side-settings', 'workspace-name', 'workspace-mode', 'crumb', 'new-ticket', 'open-agent', 'report-problem', 'menu-toggle', 'connection']) {
    const n = new El(id === 'content' ? 'main' : 'div'); n.id = id; doc.body.appendChild(n);
  }
  const sidebar = new El('aside'); sidebar.className = 'sidebar'; doc.body.appendChild(sidebar);
  doc.getElementById = id => doc.body.querySelectorAll('[id="' + id + '"]')[0] || null;
  doc.querySelectorAll = sel => doc.body.querySelectorAll(sel);
  doc.querySelector = sel => doc.body.querySelector(sel);
  return {Node, doc};
}

function page(first) {
  const {Node, doc} = dom();
  const replies = [first];
  const window = {UI:{...require('./kit_state.js')}, DashHelpers:helpers, icon:() => '<svg><path d=""/></svg>', scrollX:0, scrollY:0, scrollTo() {}, addEventListener() {}, dispatchEvent() {},
    orch:{toast() {}, enter() {}, needsIn() {}, close() {}, resolve() {}}};
  const ctx = {window, document:doc, Node, location:{hash:'#ticket/t_x'}, history:{replaceState() {}}, localStorage:{getItem:() => null, setItem() {}},
    CustomEvent:class { constructor(type, init) { this.type = type; this.detail = init?.detail; } }, MutationObserver:class { observe() {} disconnect() {} },
    setInterval:() => 0, clearInterval() {}, setTimeout:() => 0, clearTimeout() {}, addEventListener() {}, console, URL,
    fetch:url => ['/api/state', '/api/act'].includes(String(url).split('?')[0]) ? Promise.resolve(replies.shift()).then(body => ({ok:true, status:200, json:async () => body})) : new Promise(() => {})};
  window.window = window;
  vm.createContext(ctx);
  vm.runInContext([...['home', 'tickets', 'ticket', 'newticket', 'settings', 'chat'].map(p => read('pages/' + p + '.js')), read('app.js')].join('\n'), ctx);
  const main = doc.getElementById('content');
  return {
    main, replies,
    refresh:() => vm.runInContext('refresh()', ctx),
    act:(op, args) => ctx.window.orchAct(op, args),
    count:key => main.querySelectorAll('[data-key="' + key + '"]').length,
    text:() => main.textContent,
    workspace:() => vm.runInContext('state.workspace', ctx),
    poll:async next => { replies.push(next); await vm.runInContext('refresh()', ctx); },
    h:(...a) => vm.runInContext('h', ctx)(...a),
  };
}
const ticket = (extra = {}) => ({id:'t_x', title:'Fix the login form', status:'active', checklist:[{id:'c1', text:'Look', state:'doing'}], questions:[], history:[], refs:[], sessions:[], updated_at:'2026-11-11T10:00:00Z', revision:4, ...extra});
const state = (t, extra = {}) => ({workspace:'demo', now:'2026-11-11T10:00:00Z', tickets:[t], needs:[], addons:[], runs:{t_x:{running:true, claim:{agent:'claude', mode:'run'}}}, rev:'a', ...extra});
const tick = () => new Promise(r => setImmediate(r));

test('the open ticket page shows the copy line when only tickets[id].work changes in a poll', async () => {
  const p = page(state(ticket()));
  await tick(); await tick();
  assert.ok(p.text().includes('Fix the login form'), 'the ticket page is shown');
  assert.equal(p.count('work-copy'), 0);
  await p.poll(state(ticket({work:{folders:[{branch:'orch/t_x', base:'abc', sub:'', host:'m'}]}}), {rev:'b'}));
  assert.equal(p.count('work-copy'), 1, 'no reload or navigation needed');
  assert.ok(p.text().includes('orch/t_x'));
});

test('a change notice that arrives while a state fetch is running is not lost', async () => {
  // load_state reads the tickets first and `orch run status` last: a fetch that started before the copy was recorded
  // answers with the new run state but the old ticket. The notice that came meanwhile must fetch again.
  const p = page(state(ticket()));
  await tick(); await tick();
  let answer;
  p.replies.push(new Promise(r => { answer = r; }));
  const running = p.refresh();                       // e.g. the run record changed (SSE "rev")
  const notice = p.refresh();                        // the ticket file got `work` while that fetch runs
  const shared = {t_x:{running:true, claim:{agent:'claude', mode:'run'}}};
  p.replies.push(state(ticket({work:{folders:[{branch:'orch/t_x', base:'abc', sub:'', host:'m'}]}, revision:5}), {rev:'c', runs:shared}));
  answer(state(ticket(), {rev:'b', runs:shared}));
  await running; await notice; await tick(); await tick();
  assert.equal(p.count('work-copy'), 1, 'the second notice fetched the state again');
});

test('a change notice that arrives while a change is being saved is fetched at once, and once more after it', async () => {
  const p = page(state(ticket()));
  await tick(); await tick();
  let answer;
  p.replies.push(new Promise(r => { answer = r; }));
  const saving = p.act('ticket.edit', {ticket:'t_x', note:'hi', if_revision:4});
  const work = {folders:[{branch:'orch/t_x', base:'abc', sub:'', host:'m'}]};
  await p.poll(state(ticket({work, revision:5}), {rev:'a2', workspace:'demo two'}));  // ORCH-5740: it was held until the answer came
  assert.equal(p.workspace(), 'demo two', 'the page goes on while the change is saved');
  p.replies.push(state(ticket({note:'hi', work, revision:6}), {rev:'c'}));
  answer(state(ticket({note:'hi', revision:5}), {rev:'b'}));
  await saving; await tick(); await tick();
  assert.equal(p.count('work-copy'), 1);
});

test('status chip, copy line and agent bar all follow each new state', async () => {
  const p = page(state(ticket()));
  await tick(); await tick();
  const work = {folders:[{branch:'orch/t_x', base:'abc', sub:'', host:'m'}]};
  await p.poll(state(ticket({work}), {rev:'b'}));
  assert.equal(p.count('work-copy'), 1);
  assert.equal(p.count('ticket-kicker'), 1, 'a running helper is named in the header line (ORCH-70)');
  assert.equal(p.count('agent-bar'), 0, 'no second helper bar under the header');
  await p.poll(state(ticket({status:'review', work}), {rev:'c', runs:{}}));
  assert.ok(p.text().includes('Review'), 'the status chip follows the ticket');
  assert.equal(p.count('agent-bar'), 0, 'no agent bar in Review');
  await p.poll(state(ticket({status:'active'}), {rev:'d', runs:{t_x:{running:true, claim:{agent:'claude', mode:'run'}, shared_folder:{line:'"Other" is also changing this folder.'}}}}));
  assert.equal(p.count('work-copy'), 0, 'the copy line goes when the ticket no longer has one');
  assert.equal(p.count('shared-folder'), 0, 'no shared folder line, even when an older core sends one (ORCH-3046)');
  assert.equal(p.count('ticket-kicker'), 1);
});

test('a working ticket: one header line, no old Watch live, Stop in the bar, the commands in Actions (ORCH-70, ORCH-2155)', async () => {
  const live = {addons:[{name:'focus', page:{path:'/', live_session:true}}],
    runs:{t_x:{running:true, age_seconds:3120, claim:{agent:'claude', mode:'live'}}}};
  const p = page(state(ticket({status:'active', key:'ORCH-56'}), live));
  await tick(); await tick();
  const line = p.main.querySelector('[data-key="ticket-kicker"]');
  assert.ok(line, 'one line above the title');
  assert.match(line.textContent, /^ORCH-56·Working·.+·52 min$/, 'number, state, helper, minutes');
  assert.equal(p.count('agent-bar'), 0, 'no helper bar');
  assert.equal(p.count('live-session'), 0, 'no Live session card');
  assert.equal(p.count('watch-live') + p.count('live-open'), 0, 'no link to an old Focus page: the header\'s Focus button (pages/live-layer.js) opens the session');
  // ORCH-2155 (draft A): Stop takes Continue's place in the bar; the two commands sit last in Actions under For developers
  const bar = p.main.querySelector('[data-key="ticket-actions"]'), menu = p.main.querySelector('[data-key="ticket-menu-t_x"]');
  assert.ok(bar, 'the bar under the title');
  assert.equal(bar.querySelector('[data-key="ticket-stop"]')?.parentNode, bar, 'Stop sits in the bar');
  assert.equal(p.count('ticket-stop'), 1, 'Stop once');
  const dev = menu.querySelector('[aria-label="For developers"]');
  assert.ok(dev.querySelector('[data-key="live-copy-watch"]') && dev.querySelector('[data-key="live-copy-take"]'), 'the two commands in Actions');
  // ORCH-581: an empty Owner is no row at all (it waits in + Add), with or without a helper
  assert.equal(p.count('prop-owner-t_x'), 0, 'no empty Owner row while a helper works');
  // the top bar paints outside this fake page: New ticket is always an outline (B2, one filled button per view)
  assert.match(read('app.js'), /newCls = 'btn outline sm'/);
});

// ORCH-2347 (report r-1127-0539-ws): a helper on hold for its own command read as two states ("Waiting" and "Running
// a command"), and its pull request read "No checks yet" in Results but "Conflict" in References.
test('ORCH-2347: a helper waiting on its command is one state, and a conflicting pull request reads the same twice', async () => {
  const pr = 'https://github.com/o/r/pull/2984';
  const tk = ticket({status:'active', key:'ORCH-56', refs:[{kind:'github-pr', url:pr, title:'Atomic writes', status:'conflict',
    view:{kind:'github-pr', title:'Atomic writes', status:'conflict', label:'GitHub', icon:'github', group:'References'}}],
    checklist:[{id:'c1', text:'Open the pull request', done:true, evidence:[{type:'pr', ref:pr, at:'2026-11-27T05:00:00Z'}]}]});
  const hold = {state:'waiting', word:'Waiting', detail:'Waiting for its own command · 34 min'};
  const p = page(state(tk, {runs:{t_x:{running:true, age_seconds:3120, helper:hold, claim:{agent:'claude', mode:'live'}}}}));
  await tick(); await tick();
  assert.match(p.main.querySelector('[data-key="ticket-kicker"]').textContent, /^ORCH-56·Waiting·/, 'the one state word');
  assert.equal(p.main.querySelector('[data-key="ticket-sentence"]').textContent, 'Waiting for its own command · 34 min.', 'and what it is on hold for');
  assert.doesNotMatch(p.text(), /Running a command|In line/, 'no second state');
  assert.match(p.main.querySelector('.ref-state').textContent, /^Conflict$/, 'References');
  const item = require(path.join(WEB, 'pages/results-feed.js')).resultsItems(tk, null).find(it => it.type === 'pr');
  assert.equal(item.status, 'conflict', 'Results draws the same live word (the card itself: orch_ui results.test.mjs)');
});

// ORCH-581 (owner picked draft E): Properties shows only what is set; every empty property and every add-on the
// ticket has not used waits in one + Add menu; below 1100 px the same rail is a sheet behind a Properties button.
const PR_ADDON = {name:'pull-requests', ticket_fields:{section:'Pull requests', fields:[
  {key:'merge_when_green', title:'Merge when green', type:'choice', options:[{value:'off', label:'Off'}, {value:'on', label:'On'}]},
  {key:'pr', title:'Pull request', type:'text', read_only:true}]}};
const node = (p, key) => p.main.querySelector('[data-key="' + key + '"]');
test('Properties: only what is set shows; the empty ones wait in + Add (ORCH-581)', async () => {
  const p = page(state(ticket()));
  await tick(); await tick();
  for (const k of ['owner', 'due', 'done-when', 'model', 'part-of', 'release']) assert.equal(p.count('prop-' + k + '-t_x'), 0, 'no empty ' + k + ' row');
  assert.equal(p.count('human-review-t_x'), 1, 'the safety switch always shows');
  for (const k of ['owner', 'due', 'done_when', 'model', 'partOf', 'release', 'links']) assert.equal(p.count('prop-add-' + k + '-t_x'), 1, k + ' is in + Add');
  assert.doesNotMatch(p.text(), /No links yet/);
  const set = page(state(ticket({owner:'Anna', due:'2026-11-20', done_when:'It is booked'})));
  await tick(); await tick();
  for (const k of ['owner', 'due', 'done-when']) assert.equal(set.count('prop-' + k + '-t_x'), 1, k + ' shows once set');
  for (const k of ['owner', 'due', 'done_when']) assert.equal(set.count('prop-add-' + k + '-t_x'), 0, k + ' left + Add');
});
test('an add-on group shows only on a ticket that uses it; empty read-only fields stay hidden (ORCH-581)', async () => {
  const unused = page(state(ticket(), {addons:[PR_ADDON]}));
  await tick(); await tick();
  assert.equal(unused.count('fields-pull-requests'), 0, 'no Pull requests box without a pull request');
  assert.equal(unused.count('prop-add-addon:pull-requests-t_x'), 1, 'it waits in + Add');
  const used = page(state(ticket({ext:{'pull-requests':{merge_when_green:'on'}}}), {addons:[PR_ADDON]}));
  await tick(); await tick();
  const group = node(used, 'fields-pull-requests');
  assert.ok(group, 'the group shows once a field holds a value');
  assert.equal(group.querySelectorAll('dt').length, 1, 'only Merge when green; the empty read-only Pull request row is hidden');
  assert.equal(used.count('prop-add-addon:pull-requests-t_x'), 0);
});
test('below 1100 px: one Properties button opens the same rail as a sheet (ORCH-581)', async () => {
  const p = page(state(ticket({done_when:'It is booked'})));
  await tick(); await tick();
  const button = node(p, 'props-open-t_x'), rail = node(p, 'ticket-rail-t_x');
  assert.ok(button && /narrow-only/.test(button.className), 'Properties for small screens (in Actions, ORCH-2155)');
  assert.ok(button.closest('[data-key="ticket-menu-t_x"]'), 'it sits in the Actions menu');
  assert.equal(button.getAttribute('aria-controls'), 'ticket-rail-t_x');
  assert.equal(button.getAttribute('aria-expanded'), 'false');
  assert.match(button.textContent, /Properties1/, 'it counts what the rail holds besides owner and due');
  assert.ok(rail && /rail-sheet/.test(rail.className) && rail.getAttribute('data-open') === 'false', 'one rail, closed');
  const css = fs.readFileSync(path.join(__dirname, '../../../workspace/src/orch_ui/static/widgets.css'), 'utf8');
  assert.match(css, /@media\(min-width:1100px\)\{\.narrow-only\{display:none!important\}\}/);
  assert.match(css, /\.rail-sheet:not\(\[data-open=true\]\)\{display:none\}/, 'a closed sheet is out of the tab order');
});
test('the sheet: a read-only copy keeps its rail in the page; Esc and Tab are handled while it is open (ORCH-581)', () => {
  const src = read('pages/ticket.js');
  assert.match(src, /className:'stack ticket-side' \+ \(snapshot \? '' : ' rail-sheet'\)/, 'no sheet (and no hidden rail) in a read-only copy');
  assert.match(src, /role:railOpen\.id === t\.id \? 'dialog' : null, 'aria-modal':railOpen\.id === t\.id \? 'true' : null/);
  const keys = src.match(/function railKeys\(e\) \{[\s\S]*?\n\}/)[0];
  assert.match(keys, /e\.key === 'Escape'/); assert.match(keys, /e\.key !== 'Tab'/); assert.match(keys, /railNarrow\(\)/, 'only while it is a sheet');
  assert.match(src, /matchMedia\?\.\('\(min-width:1100px\)'\)/, 'a wider window closes the sheet');
});

test('planted markup in every ticket field shows as text: no element, no handler, no script link', async () => {
  const x = '<img src=x onerror=alert(1)><script>alert(2)</script>"\'><svg onload=alert(3)>';
  HTML_SET.length = 0;
  const p = page(state(ticket({
    title:'T ' + x, summary:'S ' + x, description:'D ' + x, note:'N ' + x, body:'B ' + x, done_when:'W ' + x,
    checklist:[{id:'c1', text:'C ' + x, state:'done', evidence:[
      {type:'note', ref:'E ' + x, summary:'ES ' + x, at:'2026-11-11T10:00:00Z'},
      {type:'url', ref:'javascript:alert(4)', at:'2026-11-11T10:00:00Z'},
      {type:'pr', ref:'https://example.org/"><script>alert(5)</script>', at:'2026-11-11T10:00:00Z'}]}],
    questions:[{id:'q1', text:'Q ' + x, options:['O ' + x, 'fine'], recommended:'O ' + x}],
    refs:[{kind:'url', url:'javascript:alert(6)', label:'L ' + x}, {kind:'url', url:'https://example.org/ok', label:'R ' + x}],
    history:[{at:'2026-11-11T10:00:00Z', by:'agent:x', what:'H ' + x}],
  })));
  await tick(); await tick();
  assert.ok(p.text().includes('T ' + x), 'the title shows the planted text as it is');
  assert.deepEqual(HTML_SET.filter(v => v.includes('alert(')), [], 'no ticket text reaches innerHTML');
  const walk = n => [n, ...n.childNodes.filter(c => c.nodeType === 1).flatMap(walk)];
  for (const n of walk(p.main)) {
    assert.ok(!['SCRIPT', 'IFRAME', 'OBJECT', 'EMBED'].includes(n.tagName), n.tagName);
    for (const {name, value} of n.attributes) {
      assert.ok(!/^on/i.test(name), 'handler attribute ' + name);
      if (['href', 'src', 'action', 'formaction'].includes(name)) assert.ok(!/^\s*(javascript|data|vbscript):/i.test(value), name + '=' + value);
    }
  }
});

test('h() drops a link that leaves the site once the browser strips a tab or line break', () => {
  const p = page(state(ticket()));
  for (const bad of ['/\t/evil.example', '/\n/evil.example', '/\r/evil.example', '//evil.example', '/\\evil.example', 'javascript:alert(1)', ' javascript:alert(1)', 'java\tscript:alert(1)', 'data:text/html,x'])
    assert.equal(p.h('a', {href:bad}).getAttribute('href'), null, JSON.stringify(bad));
  for (const ok of ['#ticket/t_x', '/api/files/x', 'https://example.org/a b'])
    assert.equal(p.h('a', {href:ok}).getAttribute('href'), ok);
});
