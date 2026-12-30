// The order and proposal pages say only what is true for the order's state (ORCH-5112), on a tiny DOM: the whole page
// runs, with a fake server behind fetch. Run: node --test tests/order-page-dom.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

const js = readFileSync(new URL('../src/orch_factory/web/factory.js', import.meta.url), 'utf8');

class Node_ {
  constructor(tag) { this.tag = tag; this.children = []; this.attrs = {}; this.dataset = {}; this.className = ''; this.own = ''; this.style = {}; this.listeners = {}; }
  get textContent() { return this.own + this.children.map(c => (c instanceof Node_ ? c.textContent : String(c))).join(' '); }
  set textContent(v) { this.own = String(v); this.children = []; }
  get childNodes() { return this.children; }
  append(...c) { this.children.push(...c); }
  replaceChildren(...c) { this.own = ''; this.children = c; }
  setAttribute(k, v) { this.attrs[k] = v; }
  getAttribute(k) { return this.attrs[k] ?? null; }
  hasAttribute(k) { return k in this.attrs; }
  addEventListener(t, f) { (this.listeners[t] ||= []).push(f); }
  contains() { return false; }
  focus() {}
  get classList() { const n = this; return {add: (...c) => { n.className = [n.className, ...c].join(' ').trim(); }}; }
  all(pred, out = []) { if (pred(this)) out.push(this); this.children.forEach(c => c instanceof Node_ && c.all(pred, out)); return out; }
  querySelectorAll(sel) { const tags = sel.split(',').map(x => x.trim().split('.')[0]); return this.all(n => n !== this && tags.includes(n.tag)); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}

const ID = 't_abc1234';
const HOME = {orders: [], autopilot: null, watcher: true};
const PLAN = {kind: 'run', title: 'Opening hours', goal: 'Show the hours.', line: [], crew: [], needs: [], done_means: ['It shows'], wont_do: [],
  ship: {does: 'Puts it live.', undo: 'Take it back.'}, assumptions: [], tasks: [], budget: {}, time: {active_min: 60, eta_to: '2026-12-23T07:24:00Z'}};
const ETA = '2026-12-23T07:24:00Z';
const order = more => ({id: ID, title: 'Opening hours', kind: 'run', phase: 'draft', stage: null, line: [], budget: {}, eta: null, open: null, proposal: null, ...more});

// `answers`: path -> JSON, or a status number. The page as it is after the first read.
async function open(hash, answers) {
  const nodes = {}, byId = id => (nodes[id] ||= new Node_('div'));
  const win = {addEventListener() {}, postMessage() {}, top: {}, OrchFrame: {url: u => u, chan: 'c1'}, scrollY: 0};
  win.parent = win;
  const doc = {documentElement: {dataset: {prefix: ''}}, getElementById: byId, createElement: t => new Node_(t), createElementNS: (_, t) => new Node_(t),
    createTextNode: t => t, querySelector: () => new Node_('a'), visibilityState: 'visible', activeElement: null};
  const fetch_ = async path => {
    const a = {'/api/home': HOME, ...answers}[path] ?? 404;
    return {ok: typeof a !== 'number', status: typeof a === 'number' ? a : 200, json: async () => a};
  };
  new Function('window', 'document', 'location', 'fetch', 'setInterval', 'setTimeout', 'clearTimeout', js)(
    win, doc, {origin: 'http://x', hash}, fetch_, () => 0, () => 0, () => 0);
  await new Promise(done => setImmediate(done));
  const view = byId('factory-view');
  assert.equal(view.attrs['aria-busy'], 'false', 'the page finished');
  return {words: view.textContent, buttons: view.all(n => n.tag === 'button' || (n.tag === 'a' && n.className.includes('btn'))).map(n => n.textContent),
    href: label => view.all(n => n.tag === 'a' && n.textContent === label).map(n => n.href)[0]};
}
const orderPage = o => open('#/order/' + ID, {['/api/order/' + ID]: o});
const proposalPage = o => open('#/order/' + ID + '/proposal', {['/api/order/' + ID]: o});

test('1: an order without a proposal offers no Read proposal, and its proposal page no Answer', async () => {
  assert.ok(!(await orderPage(order())).buttons.includes('Read proposal'));
  const page = await proposalPage(order());
  assert.match(page.words, /This order has no run proposal yet\./);
  assert.doesNotMatch(page.words, /still planning|You answer|before answering/);
  assert.deepEqual(page.buttons, ['Open order']);
  assert.equal(page.href('Open order'), '#/order/' + ID);
});

test('1: with an open question the proposal page still ends with Answer', async () => {
  const o = order({phase: 'proposed', eta: ETA, proposal: PLAN, open: {q: 'q1', kind: 'factory:start', text: 'Start?', options: ['Start', 'Edit', 'Not now']}});
  assert.ok((await orderPage(o)).buttons.includes('Read proposal'));
  const page = await proposalPage(o);
  assert.ok(page.buttons.includes('Answer') && !page.buttons.includes('Start'));
  assert.match(page.words, /[Rr]eady around/);
});

test('2: after Not now the proposal page says Saved for later and offers Start; one word for it everywhere', async () => {
  const o = order({phase: 'parked', proposal: PLAN});
  const page = await proposalPage(o);
  assert.match(page.words, /Run proposal · Saved for later/);
  assert.ok(page.buttons.includes('Start') && !page.buttons.includes('Answer'));
  assert.doesNotMatch(page.words, /[Rr]eady around/);
  const home = await open('#/', {'/api/home': {...HOME, orders: [o]}});
  for (const p of [home, await orderPage(o)]) { assert.match(p.words, /Saved for later/); assert.doesNotMatch(p.words, /Parked/); }
});

test('2: a started run with nothing open ends its proposal page without a button', async () => {
  const page = await proposalPage(order({phase: 'started', stage: 'build', eta: ETA, proposal: PLAN}));
  assert.deepEqual(page.buttons, ['Run details']);
});

test('3: a shipped order says Shipped once and no Ready around', async () => {
  const page = await orderPage(order({phase: 'shipped', stage: 'shipped', proposal: PLAN}));
  assert.doesNotMatch(page.words, /Stage: Shipped|Ready around/);
  assert.match((await orderPage(order({phase: 'started', stage: 'build', eta: ETA, proposal: PLAN}))).words, /Stage: Build · Ready around/);
});

test('4: every ticket status in Team now has a plain word', async () => {
  const want = {open: 'not started', todo: 'not started', ready: 'to do', active: 'working', waiting: 'waiting', review: 'in review', done: 'done', dropped: "won't do"};
  for (const [status, word] of Object.entries(want)) {
    const page = await orderPage(order({phase: 'started', proposal: PLAN, crew: [{ticket: null, title: 'Form', role: 'builder', agent: 'standin', status}]}));
    assert.ok(page.words.includes('Builder · Standin · ' + word), status);
  }
  const odd = await orderPage(order({phase: 'started', proposal: PLAN, crew: [{ticket: null, title: 'Form', role: 'builder', agent: 'standin', status: 'new_raw'}]}));
  assert.doesNotMatch(odd.words, /new_raw/);
});

test('5: a missing order leads back to Factory; Try again only where it can help', async () => {
  for (const hash of ['#/order/' + ID, '#/order/' + ID + '/proposal']) {
    const page = await open(hash, {});
    assert.match(page.words, /This order no longer exists/);
    assert.deepEqual(page.buttons, ['Back to Factory']);
    assert.equal(page.href('Back to Factory'), '#/');
  }
  for (const [hash, answers] of [['#/nowhere', {}], ['#/order/' + ID + '/stop/9', {['/api/order/' + ID]: order({stops: []})}], ['#/order/' + ID + '/draft/9', {['/api/order/' + ID]: order()}]]) {
    const page = await open(hash, answers);
    assert.match(page.words, /This page does not exist/, hash);
    assert.deepEqual(page.buttons, ['Back to Factory']);
  }
  const slow = await orderPage(503);
  assert.match(slow.words, /did not answer in time/);
  assert.deepEqual(slow.buttons, ['Try again', 'Back to Factory']);
  assert.deepEqual((await open('#/', {'/api/home': 503})).buttons, ['Try again']);
  assert.deepEqual((await open('#/', {'/api/home': 404})).buttons, ['Try again'], 'the home has no way back to itself');
});

// ORCH-5055: an order that is only an idea shows what has content and one line about the rest.
const EMPTY = ['The stages are not planned yet.', 'Budget health: not known yet.', 'Nobody assigned yet.', 'Nothing changed during the run.', 'No activity recorded.', 'No changes proposed.', 'No checks yet.'];
const REST = 'Stages, time and budget, team, changes, activity and pauses show here once ';
const idea = more => order({drafts: [{v: 1, at: ETA}], agent_draft: false, ...more});
const ideaPage = o => open('#/order/' + ID, {['/api/order/' + ID]: o, ['/api/order/' + ID + '/draft/1']: {v: 1, text: 'Show the opening hours on one page\n'}});

test('5055: a new idea shows where it stands, your idea, and one line about the rest', async () => {
  const page = await ideaPage(idea());
  for (const sentence of EMPTY) assert.ok(!page.words.includes(sentence), sentence);
  assert.match(page.words, /Waiting for your helper to write the first draft\./);
  assert.match(page.words, /Your idea\s+Show the opening hours on one page\s+Version 1/);
  assert.ok(page.words.includes(REST + 'the draft is there.'), page.words);
  assert.deepEqual(page.buttons, ['Open the ticket']);
});

test('5055: a section with content stays and leaves the line', async () => {
  const page = await ideaPage(idea({activity: [{at: ETA, text: 'Factory: idea filed'}], tiny: [{what: 'New words', minutes: 4}]}));
  assert.match(page.words, /Factory: idea filed/);
  assert.match(page.words, /New words/);
  assert.match(page.words, /Stages, time and budget, team, changes and pauses show here once/);
});

test('5055: a ready draft keeps Drafts, and the line waits for the run', async () => {
  const page = await ideaPage(idea({agent_draft: true, drafts: [{v: 1}, {v: 2}]}));
  assert.match(page.words, /Your draft is ready/);
  assert.doesNotMatch(page.words, /Your idea/);
  assert.match(page.words, /Version 2/);
  assert.ok(page.words.includes(REST + 'the run is planned.'));
});

test('5055: after the draft stage every section is there as before', async () => {
  const page = await ideaPage(order({phase: 'started', proposal: PLAN}));
  for (const sentence of EMPTY) assert.ok(page.words.includes(sentence), sentence);
  assert.ok(!page.words.includes(REST));
});

test('6: the head counts every card that needs you, not the orders (ORCH-6729)', async () => {
  const built = {stage: 'build', tickets: ['t_crew0001'], tasks: [{ticket: 't_crew0001', title: 'Text', pictures: [], tests: null}]};
  const o = order({phase: 'started', stage: 'build', proposal: PLAN, results: [built], reviews: [built],
    open: {q: 'q2', kind: 'change', text: 'Add?', options: ['Accept', 'Edit'], data: {title: 'A map', adds_min: 25}}});
  const page = await open('#/', {'/api/home': {...HOME, orders: [o]}});
  assert.match(page.words, /2 things in Factory need you/);
  assert.match((await open('#/', {'/api/home': {...HOME, orders: [{...o, results: [], reviews: []}]}})).words, /1 thing in Factory needs you/);
});
