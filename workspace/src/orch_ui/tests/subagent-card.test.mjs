import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import {readFileSync} from 'node:fs';

// ORCH-3564 (FERN-50): UI.subagent, a helper's own subagent as one small card in the Chat: running, finished, failed,
// Show more, one card per task (the open state and the finish pulse follow o.key), text only through textContent.
const read = f => readFileSync(new URL('../static/' + f, import.meta.url), 'utf8');

class N {
  constructor(tag) { this.tag = tag; this.children = []; this.attrs = {}; this.dataset = {}; this.className = ''; this.own = ''; this.hidden = false; this.on = {}; this.id = ''; }
  set textContent(v) { this.own = String(v); this.children = []; }
  get textContent() { return this.own + this.children.map(c => c.textContent).join(''); }
  set innerHTML(v) { this.own = ''; }
  get childNodes() { return this.children; }
  get classList() {
    const n = this, get = () => n.className.split(' ').filter(Boolean);
    return {contains: c => get().includes(c), add: c => { if (!get().includes(c)) n.className = [...get(), c].join(' '); },
      toggle: (c, on) => { const has = get().includes(c), want = on === undefined ? !has : on; n.className = (want ? [...get().filter(x => x !== c), c] : get().filter(x => x !== c)).join(' '); return want; }};
  }
  append(...c) { c.forEach(x => this.children.push(typeof x === 'string' ? Object.assign(new N('#text'), {own: x}) : x)); }
  setAttribute(k, v) { this.attrs[k] = v; }
  getAttribute(k) { return this.attrs[k]; }
  addEventListener(e, f) { this.on[e] = f; }
  all(pred, out = []) { if (pred(this)) out.push(this); this.children.forEach(c => c.all(pred, out)); return out; }
  cls(c) { return this.all(n => n.className.split(' ').includes(c))[0]; }
  btns() { return this.all(n => n.tag === 'button').map(b => b.textContent); }
}

function load() {
  const made = [], intervals = [];
  const document = {createElement: t => new N(t), createTextNode: t => Object.assign(new N('#text'), {own: String(t)}),
    createElementNS: (_, t) => new N(t), querySelectorAll: () => []};
  const UI = {copyText: async v => { made.push(v); return true; }, statusIcon: name => Object.assign(new N('svg'), {className: 'st ' + name})};
  vm.runInNewContext(read('widgets.js'), {window: {UI}, document, setTimeout, clearTimeout, setInterval: f => { intervals.push(f); return 1; }, clearInterval: () => {}, console, Date, Math, Number, String, Map, Set});
  // widgets.js defines its own statusIcon: keep the stub's simple one for the test
  UI.statusIcon = name => Object.assign(new N('svg'), {className: 'st ' + name});
  return {UI, made, intervals};
}
const DONE = {name: 'Verify ADF slice', engine: 'Claude', state: 'done', at: '2026-12-09T10:38:00Z', end: '2026-12-09T10:44:00Z',
  teaser: 'All 4 items confirmed.', text: '**DEV** all confirmed', tech: {task: 'abead45a137a7875a', tool: 'toolu_01', file: '/tmp/x.output'}};

test('finished: name, engine chip, finish time and length, teaser, Show more opens the report', () => {
  const {UI} = load();
  const c = UI.subagent(DONE, {key: 'k1', time: t => t.slice(11, 16)});
  assert.equal(c.dataset.state, 'done');
  assert.equal(c.cls('subagent-name').textContent, 'Verify ADF slice');
  assert.equal(c.cls('subagent-engine').textContent, 'Claude');
  assert.equal(c.cls('subagent-sub').textContent, 'Finished · 10:44 · 6 min');
  assert.equal(c.cls('subagent-teaser').textContent, 'All 4 items confirmed.');
  const body = c.cls('subagent-body'), more = c.cls('subagent-more');
  assert.equal(body.hidden, true);
  assert.equal(more.textContent, 'Show more');
  more.on.click();
  assert.equal(body.hidden, false);
  assert.equal(more.getAttribute('aria-expanded'), 'true');
  assert.equal(more.textContent, 'Show less');
  assert.ok(c.cls('subagent-report').textContent.includes('**DEV** all confirmed'), 'no md renderer: the plain words');
  assert.deepEqual(c.cls('subagent-tech').children.map(n => n.textContent), ['Task: abead45a137a7875a', 'Tool call: toolu_01', 'Report file: /tmp/x.output']);
});

test('the open state stays when the card is drawn again for the same task', () => {
  const {UI} = load();
  UI.subagent(DONE, {key: 'k2'}).cls('subagent-more').on.click();
  assert.equal(UI.subagent(DONE, {key: 'k2'}).cls('subagent-body').hidden, false);
  assert.equal(UI.subagent(DONE, {key: 'other'}).cls('subagent-body').hidden, true);
});

test('running: spinning icon, moving line, a live timer, no Show more without a report', () => {
  const {UI, intervals} = load();
  const since = new Date(Date.now() - 178 * 1000).toISOString();
  const c = UI.subagent({name: 'PROD', engine: 'Claude', state: 'running', at: since, since}, {key: 'k3'});
  assert.equal(c.dataset.state, 'running');
  assert.ok(c.cls('st').className.includes('working'));
  assert.ok(c.cls('subagent-line'), 'the thin moving line');
  assert.match(c.cls('subagent-clock').textContent, /^(2:5[89]|3:[0-5][0-9])$/);
  assert.equal(c.cls('subagent-clock').dataset.since, since);
  assert.equal(c.cls('subagent-clock').attrs['aria-hidden'], 'true', 'the ticking timer is not read out in the chat log');
  assert.equal(intervals.length, 1, 'one timer for every running card');
  assert.equal(c.cls('subagent-more'), undefined);
});

test('the same card turning from running to finished gets the one short pulse; a card drawn again does not', () => {
  const {UI} = load();
  UI.subagent({name: 'X', state: 'running', at: DONE.at, since: DONE.at}, {key: 'k4'});
  assert.ok(UI.subagent(DONE, {key: 'k4'}).classList.contains('subagent-just'));
  assert.ok(!UI.subagent(DONE, {key: 'k4'}).classList.contains('subagent-just'));
});

test('failed: plain words, the danger icon, Copy report copies the report, Ask a follow-up hands the card over', async () => {
  const {UI, made} = load();
  let asked = null;
  const c = UI.subagent({name: 'Codex review', engine: 'Codex', state: 'failed', at: '2026-12-09T10:46:00Z', teaser: 'Could not write the file.', text: 'The run ended without output.'},
    {key: 'k5', time: t => t.slice(11, 16), onAsk: x => { asked = x.name; }});
  assert.equal(c.cls('subagent-sub').textContent, 'Stopped with an error · 10:46');
  assert.ok(c.cls('st').className.includes('needs'));
  assert.deepEqual(c.btns(), ['Show more', 'Copy report', 'Ask a follow-up']);
  const [, copy, ask] = c.all(n => n.tag === 'button');
  await copy.on.click();
  assert.deepEqual(made, ['The run ended without output.']);
  assert.equal(copy.textContent, 'Copied');
  ask.on.click();
  assert.equal(asked, 'Codex review');
});

test('clock and length words', () => {
  const {UI} = load();
  assert.equal(UI.subagentClock(5), '0:05');
  assert.equal(UI.subagentClock(3725), '1:02:05');
  assert.equal(UI.subagentLong(20), 'under a minute');
  assert.equal(UI.subagentLong(95 * 60), '1 h 35 min');
});

test('every gallery sample with a start time passes the time formatter (no raw ISO time, FERN-50 nit)', () => {
  const src = read('gallery-results.js');
  const calls = src.split('UI.subagent(').slice(1).map(s => s.split(/UI\.subagent\(|\n  \}/)[0]);
  const timed = calls.filter(c => /\bat: '/.test(c));
  assert.ok(timed.length >= 2);
  timed.forEach(c => assert.match(c, /\{key: '[^']+'[^}]*\btime\b/));
});
