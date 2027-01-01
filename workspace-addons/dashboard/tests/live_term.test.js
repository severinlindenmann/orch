'use strict';
// ORCH-744: the terminal view in the layer (pages/liveterm.js). Which pane bodies get the real screen, and that the
// one terminal of a session moves into a pane the layer drew again (its typing state and screen stay).
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/liveterm.js'), 'utf8');
class N {
  constructor(attrs = {}) { this.dataset = attrs.dataset || {}; this.children = []; this.parentNode = null; this.hidden = false; this.sel = attrs.sel || {}; }
  querySelector(s) { return this.sel[s] || null; }
  closest() { return null; }
  after(n) { this.parentNode.append(n); }
  append(n) { if (n.parentNode) n.remove(); n.parentNode = this; this.children.push(n); }
  remove() { const p = this.parentNode; if (p) p.children.splice(p.children.indexOf(this), 1); this.parentNode = null; }
}
function load(extra = {}) {
  const made = [], streams = [], posts = [];
  class ES {
    constructor(url) { this.url = url; this.on = {}; this.readyState = 1; this.closed = false; streams.push(this); }
    addEventListener(t, f) { this.on[t] = f; }
    emit(t, data) { this.on[t]({data}); }
    close() { this.closed = true; this.readyState = 2; }
  }
  const ctx = {
    module: {exports: {}}, Date, Map, setTimeout, clearTimeout, encodeURIComponent, JSON, EventSource: ES,
    window: {UI: {term: o => {
      const el = new N(); let typing = false;
      const ui = {el, o, got: [], hello: h => ui.got.push(['hello', h]), screen: x => ui.got.push(['screen', x]), write: b => ui.got.push(['out', b]),
        size: z => ui.got.push(['size', z]), end: w => ui.got.push(['end', w]), show: w => ui.got.push(['show', w]),
        typingBy: by => ui.got.push(['typing', by]),
        setTyping: on => { typing = !!on; }, typing: () => typing, back() { ui.backs = (ui.backs || 0) + 1; }, dispose() { ui.disposed = true; }};
      made.push(ui); return ui;
    }}},
    document: {hidden: false, contains: n => { for (let x = n; x; x = x.parentNode) if (x.attached) return true; return false; }},
    fetch: async (url, init) => { posts.push([url, JSON.parse(init.body)]); const a = ctx.answer || {ok: true, status: 200, text: ''}; return {ok: a.ok, status: a.status, text: async () => a.text}; },
  };
  Object.assign(ctx, extra);
  vm.createContext(ctx);
  vm.runInContext(source, ctx);
  return {api: ctx.module.exports, made, streams, posts, ctx};
}
const body = (id, more = {}) => {
  const pre = new N();
  const b = new N({dataset: {liveBody: id, liveView: 'term', ...(more.dataset || {})}, sel: {'[data-live-lines]': pre, ...(more.sel || {})}});
  b.append(pre); b.attached = true;
  return {b, pre};
};

test('a ticket pane shows the terminal only in Terminal view; the plain terminal always, other sessions without a ticket never', () => {
  const {api} = load();
  assert.equal(api.liveTermWanted(body('t_a', {dataset: {liveView: undefined}}).b), false, 'no Terminal chosen: the pane keeps its last lines');
  assert.equal(api.liveTermWanted(body('t_a', {dataset: {liveView: 'chat'}, sel: {'[data-live-chat]': new N()}}).b), false);
  assert.equal(api.liveTermWanted(body('t_a', {dataset: {liveView: 'term'}, sel: {'[data-live-chat]': new N()}}).b), true);
  assert.equal(api.liveTermWanted(body('t_term01', {dataset: {liveKind: 'terminal'}}).b), true, 'the plain terminal');
  assert.equal(api.liveTermWanted(body('t_mgr001', {dataset: {liveKind: 'manager'}}).b), true, 'the Manager shows its terminal like a helper (ORCH-1756)');
});

test('no live helper: no terminal; a live one: one terminal and one stream per session, the last lines hidden', () => {
  const {api, made, streams} = load();
  const {b, pre} = body('t_a');
  api.liveTermApply(b, null);
  assert.equal(made.length, 0);
  api.liveTermApply(b, {id: 't_a'});
  api.liveTermApply(b, {id: 't_a'});
  assert.equal(made.length, 1);
  assert.equal(made[0].el.parentNode, b);
  assert.equal(pre.hidden, true);
  assert.deepEqual(streams.map(x => x.url), ['/api/term/stream?ticket=t_a']);
});

test('the plain terminal opens its stream without a live helper', () => {
  const {api, streams} = load();
  const {b} = body('t_term01', {dataset: {liveKind: 'terminal'}});
  api.liveTermApply(b, null);
  assert.deepEqual(streams.map(x => x.url), ['/api/term/stream?ticket=t_term01']);
});

test('the bridge\'s events go to the terminal; an end closes the stream and it opens again only later', () => {
  const {api, made, streams} = load();
  const {b} = body('t_a');
  api.liveTermApply(b, {id: 't_a'});
  const es = streams[0];
  es.emit('hello', '{"typing_allowed":true}');
  es.emit('screen', '{"cols":80,"rows":24,"data":"aGk="}');
  es.emit('out', 'eA==');
  es.emit('size', '{"cols":90,"rows":20}');
  es.emit('end', '{"state":"none"}');
  assert.deepEqual(JSON.parse(JSON.stringify(made[0].got)), [['hello', {typing_allowed: true}], ['screen', {cols: 80, rows: 24, data: 'aGk='}],
    ['out', 'eA=='], ['size', {cols: 90, rows: 20}], ['end', 'none']]);
  assert.equal(es.closed, true);
  api.liveTermApply(b, {id: 't_a'});
  assert.equal(streams.length, 1, 'not opened again at once');
});

test('typing and a new size go to the bridge\'s input and size addresses for this session, named by this page', async () => {
  const {api, made, posts, streams} = load();
  const {b} = body('t_a');
  api.liveTermApply(b, {id: 't_a'});
  streams[0].emit('hello', '{"typing_allowed":true,"page":"p1"}');
  const r = await made[0].o.onInput('ls\r');
  await made[0].o.onSize({cols: 120, rows: 30});
  assert.equal(r.ok, true);
  assert.deepEqual(JSON.parse(JSON.stringify(posts)), [['/api/term/input', {ticket: 't_a', data: 'ls\r', page: 'p1'}],
    ['/api/term/size', {ticket: 't_a', cols: 120, rows: 30, page: 'p1'}]]);
});

test('one page types at a time: Let me type claims it, off gives it back, another page taking it is heard (ORCH-883)', async () => {
  const {api, made, posts, streams} = load();
  const {b} = body('t_a');
  api.liveTermApply(b, {id: 't_a'});
  await made[0].o.onTyping(true, false);
  assert.equal(posts.length, 0, 'no stream hello yet: nothing to claim with');
  streams[0].emit('hello', '{"typing_allowed":true,"page":"p1"}');
  await made[0].o.onTyping(true, false);
  await made[0].o.onTyping(false, false);
  await made[0].o.onTyping(false, true);  // another page took it: nothing to give back
  assert.deepEqual(JSON.parse(JSON.stringify(posts)), [['/api/term/typing', {ticket: 't_a', page: 'p1', on: true}],
    ['/api/term/typing', {ticket: 't_a', page: 'p1', on: false}]]);
  streams[0].emit('typing', '{"by":"other"}');
  assert.deepEqual(made[0].got.at(-1), ['typing', 'other']);
});

test('the layer draws the pane again: the same terminal moves in and gets the keyboard back', () => {
  const {api, made} = load();
  const first = body('t_a');
  api.liveTermApply(first.b, {id: 't_a'});
  made[0].setTyping(true);
  const again = body('t_a');
  api.liveTermApply(again.b, {id: 't_a'});
  assert.equal(made.length, 1, 'no second terminal');
  assert.equal(made[0].el.parentNode, again.b);
  assert.equal(made[0].typing(), true);
  assert.equal(made[0].backs, 2);
});

test('switching the pane to Chat takes the terminal out, stops typing and closes the stream', () => {
  const {api, made, streams} = load();
  const {b} = body('t_a');
  api.liveTermApply(b, {id: 't_a'});
  made[0].setTyping(true);
  b.dataset.liveView = 'chat'; b.sel['[data-live-chat]'] = new N();
  api.liveTermApply(b, {id: 't_a'});
  assert.equal(made[0].el.parentNode, null);
  assert.equal(made[0].typing(), false);
  assert.equal(streams[0].closed, true);
});

test('the layer drew the pane again and it now shows Chat: the terminal in the old body stops at once', () => {
  const {api, made, streams} = load();
  const first = body('t_a');
  api.liveTermApply(first.b, {id: 't_a'});
  made[0].setTyping(true);
  first.b.attached = false;  // replaced by the repaint
  const again = body('t_a', {dataset: {liveView: 'chat'}, sel: {'[data-live-chat]': new N()}});
  api.liveTermApply(again.b, {id: 't_a'});
  assert.equal(made[0].typing(), false);
  assert.equal(streams[0].closed, true);
});

test('a stream error: reconnecting says so (no typing); refused says error and opens again only later', () => {
  const {api, made, streams} = load();
  const {b} = body('t_a');
  api.liveTermApply(b, {id: 't_a'});
  streams[0].readyState = 0; streams[0].onerror();
  assert.deepEqual(made[0].got.at(-1), ['show', 'loading']);
  streams[0].readyState = 2; streams[0].onerror();
  assert.deepEqual(made[0].got.at(-1), ['show', 'error'], 'the error is the last word, not the close');
  api.liveTermApply(b, {id: 't_a'});
  assert.equal(streams.length, 1);
});

// ORCH-3959: the terminal could not keep its screen (its drawing was taken back): the whole screen comes again at once,
// on a new stream (hello + screen), not after the usual wait.
test('a terminal that lost its screen gets the whole screen again at once on a new stream', () => {
  const {api, made, streams} = load();
  const {b} = body('t_a');
  api.liveTermApply(b, {id: 't_a'});
  streams[0].emit('hello', '{"typing_allowed":true,"page":"p1"}');
  made[0].o.onStale();
  assert.equal(streams[0].closed, true);
  api.liveTermApply(b, {id: 't_a'});
  assert.equal(streams.length, 2, 'opened again at once');
});

// ORCH-3959: typing found no stream of this page on the server (409, the screen looked live): the toast says so and the
// stream opens again at once, so the page shows the screen as it is now instead of a stale or empty one.
test('typing that finds the screen closed opens the stream again at once', async () => {
  const toasts = [];
  const {api, made, streams, ctx} = load();
  ctx.window.orch = {toast: t => toasts.push(t)};
  ctx.window.DashHelpers = {answerText: (st, t) => t};
  const {b} = body('t_a');
  api.liveTermApply(b, {id: 't_a'});
  streams[0].emit('hello', '{"typing_allowed":true,"page":"p1"}');
  ctx.answer = {ok: false, status: 409, text: 'There is no live session to type into.'};
  await made[0].o.onInput('x');
  assert.equal(toasts.length, 1);
  assert.equal(streams[0].closed, true);
  api.liveTermApply(b, {id: 't_a'});
  assert.equal(streams.length, 2, 'opened again at once');
  ctx.answer = {ok: false, status: 409, text: 'There is no live session to type into.'};
  streams[1].emit('hello', '{"typing_allowed":true,"page":"p2"}');
  const late = made[0].o.onInput('late');  // went out on the new stream; an answer to a key of the old one must not close it
  ctx.answer = {ok: true, status: 200, text: ''};
  await late;
  assert.equal(streams[1].closed, true, 'a 409 on the new stream itself does reopen');
  api.liveTermApply(b, {id: 't_a'});
  assert.equal(streams.length, 3);
  const es3 = streams[2];
  ctx.answer = {ok: false, status: 409, text: 'There is no live session to type into.'};
  const t = api.liveTerms.get('t_a'); const old = t.es; t.es = streams[1];  // a key sent while the old stream was open
  const p = made[0].o.onInput('z'); t.es = old; await p;
  assert.equal(es3.closed, false, 'a late 409 from a key of an earlier stream keeps the new one');
  ctx.answer = {ok: false, status: 409, text: 'Another page is typing into this screen now.'};
  streams[1].closed = false;
  await made[0].o.onInput('y');
  assert.equal(es3.closed, false, 'another page typing keeps the stream');
});

test('a terminal no pane shows stops typing and closes its stream at the next tick; later it is freed', () => {
  const {api, made, streams} = load();
  const {b} = body('t_a');
  api.liveTermApply(b, {id: 't_a'});
  made[0].setTyping(true);
  b.attached = false;
  api.liveTermTick();
  assert.equal(made[0].typing(), false);
  assert.equal(streams[0].closed, true, 'the bridge serves few pages: the stream closes at once');
  assert.equal(api.liveTerms.size, 1, 'kept a while for a pane that opens again');
});

test('served as a page module and loaded after the layer and the kit terminal', () => {
  const server = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/server.py'), 'utf8');
  assert.match(server, /\|liveterm\)\\\.js/);
  const html = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/index.html'), 'utf8');
  const at = s => html.indexOf(s);
  assert.ok(at('kit/term.js') > 0 && at('kit/term.css') > 0);
  assert.ok(at('pages/live-layer.js') < at('pages/liveterm.js') && at('pages/liveterm.js') < at('src="app.js"'));
});

test('ORCH-1797: a one-step helper (Windows has no live screen) shows its log under one plain line, never an empty terminal', () => {
  const {api, made, streams} = load();
  const note = new N();
  const {b, pre} = body('t_a', {sel: {'[data-live-log-note]': note}});
  api.liveTermApply(b, {id: 't_a', mode: 'live'});
  assert.equal(made.length, 1, 'a live helper still gets its real screen');
  assert.equal(pre.hidden, true); assert.equal(streams.length, 1); assert.equal(note.hidden, true);
  const win = load(), note2 = new N(), two = body('t_b', {sel: {'[data-live-log-note]': note2}});
  win.ctx.window.LiveSessions = {windows: true};
  two.pre.hidden = true;
  win.api.liveTermApply(two.b, {id: 't_b', mode: 'oneshot', lines: ['Reading the ticket', 'Running pytest']});
  assert.equal(win.made.length, 0, 'no terminal for a helper without a screen');
  assert.equal(win.streams.length, 0, 'no stream that could only end at once');
  assert.equal(two.pre.hidden, false, 'its log shows');
  assert.equal(note2.hidden, false);
  assert.equal(note2.textContent, 'This Windows has no live screen (it needs Windows 10 version 1809 or later). This is the helper’s log.');
  win.ctx.window.LiveSessions = {windows: false};
  win.api.liveTermApply(two.b, {id: 't_b', mode: 'oneshot', lines: []});
  assert.equal(two.pre.hidden, true, 'nothing written yet: no empty box');
  assert.match(note2.textContent, /^This helper runs in one step, so it has no live screen\. This is the helper’s log\. Nothing is in it yet\.$/);
  const chat = body('t_b', {dataset: {liveView: 'chat'}, sel: {'[data-live-chat]': new N(), '[data-live-log-note]': note2}});
  win.api.liveTermApply(chat.b, {id: 't_b', mode: 'oneshot', lines: ['x']});
  assert.equal(note2.hidden, true, 'the Chat view keeps its own look');
});

test('r-1128-1616-ws: a one-step helper says its own reason (no_live) above its log, on any platform', () => {
  const words = {'no-tmux': 'No live terminal because tmux is not installed.', 'scheduled': 'The automation started it.'};
  for (const [why, text] of Object.entries(words)) {
    const {api, made, ctx} = load(), note = new N(), {b} = body('t_c', {sel: {'[data-live-log-note]': note}});
    ctx.window.DashHelpers = {noLiveWhy: w => words[w] || ''};
    ctx.window.LiveSessions = {windows: true};  // the run's own reason wins over the platform guess
    api.liveTermApply(b, {id: 't_c', mode: 'oneshot', no_live: why, lines: ['● Bash(ls)']});
    assert.equal(made.length, 0);
    assert.equal(note.hidden, false);
    assert.equal(note.textContent, text + ' This is the helper’s log.');
  }
  const {api, ctx} = load(), note = new N(), {b} = body('t_d', {sel: {'[data-live-log-note]': note}});
  ctx.window.DashHelpers = {noLiveWhy: () => ''};
  api.liveTermApply(b, {id: 't_d', mode: 'oneshot', no_live: 'unknown', lines: ['x']});
  assert.equal(note.textContent, 'This helper runs in one step, so it has no live screen. This is the helper’s log.', 'an unknown reason: the general line');
});

test('ORCH-2203: liveTermSend types the text without Enter into a shown terminal, helper or plain', async () => {
  for (const plain of [false, true]) {
    const {api, streams, posts, ctx} = load();
    const {b} = body('s1', {dataset: {liveKind: plain ? 'terminal' : ''}});
    ctx.liveLayerFill = () => api.liveTermApply(b, {});
    ctx.liveViewOf = () => 'term'; ctx.liveViewSet = () => {};
    const done = api.liveTermSend('s1', 'npm test', {plain, wait: 2000});
    await new Promise(r => setTimeout(r, 50));
    streams[0].emit('hello', JSON.stringify({page: 'p1', typing_allowed: true}));
    const r = await done;
    assert.equal(r.ok, true);
    assert.deepEqual(posts.at(-1), ['/api/term/input', {ticket: 's1', data: 'npm test', page: 'p1'}]);
    assert.ok(!/[\r\n]/.test(posts.at(-1)[1].data));
  }
});

test('ORCH-2203: liveTermSend says what to do when the terminal does not open', async () => {
  const {api, ctx} = load();
  ctx.liveLayerFill = () => {};
  const r = await api.liveTermSend('s2', 'ls', {plain: true, wait: 150});
  assert.equal(r.ok, false);
  assert.match(r.text, /try again/i);
});

// ORCH-2185 (Focused review D): Review's side panel shows a session's terminal in its own host, the same one terminal
// and stream as a live pane's; a terminal a pane shows now stays there; the tick closes it once the panel is gone.
test('the side panel mounts the one terminal of a session, never takes it from a pane, and closes it when gone', () => {
  const {api, made, streams} = load();
  const host = new N(); host.attached = true;
  assert.equal(api.liveTermMount(host, '../x', 'Helper'), false, 'only a session id');
  assert.equal(api.liveTermMount(host, 't_abcdef', 'Helper'), true);
  assert.equal(made.length, 1); assert.equal(streams.length, 1);
  assert.equal(made[0].el.parentNode, host);
  assert.match(streams[0].url, /ticket=t_abcdef$/);
  assert.equal(api.liveTermMount(host, 't_abcdef', 'Helper'), true, 'drawn again: the same terminal');
  assert.equal(made.length, 1); assert.equal(streams.length, 1, 'one stream per session');
  const {b} = body('t_pane01');
  api.liveTermApply(b, {id: 't_pane01'});
  const other = new N(); other.attached = true;
  assert.equal(api.liveTermMount(other, 't_pane01', 'Helper'), false, 'a pane shows it: it stays there');
  assert.equal(made[1].el.parentNode, b);
  host.attached = false;
  api.liveTermTick();
  assert.equal(streams[0].closed, true, 'no page shows it: the stream closes');
});

// ORCH-2508: "the terminal cannot be activated". A browser has six connections to the dashboard for all its tabs,
// and every open terminal held one for good: with terminals open in two tabs the typing request never left the browser.
test('ORCH-2508: a tab nobody looks at gives its terminal streams back after a while and takes them again when shown', () => {
  const clock = {t: 1000000};
  const {api, made, streams, ctx} = load({Date: {now: () => clock.t}});
  const {b} = body('t_a');
  api.liveTermApply(b, {id: 't_a'});
  made[0].setTyping(true);
  ctx.document.visibilityState = 'hidden';
  api.liveTermTick();
  assert.equal(streams[0].closed, false, 'a short look at another tab changes nothing');
  clock.t += 19000; api.liveTermTick();
  assert.equal(streams[0].closed, false);
  clock.t += 2000; api.liveTermTick();
  assert.equal(streams[0].closed, true, 'hidden for 20 seconds: the connection is free for the tab the person uses');
  assert.deepEqual(made[0].got.at(-1), ['show', 'loading'], 'no typing into a screen that no longer updates');
  api.liveTermApply(b, {id: 't_a'}); api.liveTermTick();
  assert.equal(streams.length, 1, 'not opened again while hidden');
  ctx.document.visibilityState = 'visible';
  api.liveTermTick();
  assert.equal(streams.length, 2, 'shown again: the screen comes back by itself');
  assert.equal(streams[1].closed, false);
  ctx.document.visibilityState = 'hidden'; api.liveTermTick();
  ctx.document.visibilityState = 'visible'; clock.t += 60000; api.liveTermTick();
  assert.equal(streams[1].closed, false, 'the time away starts again with every look away');
});

test('ORCH-2508: at most four terminal streams in one tab, so requests always find a free connection', () => {
  const {api, streams} = load();
  const bodies = ['t_a', 't_b', 't_c', 't_d', 't_e'].map(id => body(id));
  bodies.forEach(({b}) => api.liveTermApply(b, {id: b.dataset.liveBody}));
  assert.equal(streams.length, 4);
  assert.equal(api.liveTermStreams(), 4);
  bodies[0].b.attached = false; api.liveTermTick();  // one pane closed: the fifth gets its stream
  assert.equal(api.liveTermStreams(), 4);
  assert.deepEqual(streams.map(x => x.url).at(-1), '/api/term/stream?ticket=t_e');
});

test('ORCH-2508: a typing request that gets no answer ends after a while and says what to do', async () => {
  let fire = null;
  const {api, ctx} = load({
    AbortController,
    setTimeout: (f, ms) => { if (ms === 10000) fire = f; return 1; }, clearTimeout: () => {},
  });
  ctx.fetch = (url, init) => new Promise((_, no) => init.signal.addEventListener('abort', () => no(new Error('aborted'))));
  const asked = api.liveTermPost('/api/term/typing', {ticket: 't_a', page: 'p1', on: true});
  assert.equal(typeof fire, 'function', 'the request has a time limit');
  fire();
  const r = await asked;
  assert.equal(r.ok, false);
  assert.equal(r.text, api.LIVE_TERM_LATE);
  assert.match(r.text, /not sent/);
  assert.match(r.text, /click the screen and type again/);
});

// ORCH-4294: a screen held back by the limit of open streams says so; a refused stream (503) says it could not open
test('ORCH-4294: the fifth terminal is held back and says so, the open four keep their streams', () => {
  const {api, made, streams} = load();
  for (const id of ['t_a', 't_b', 't_c', 't_d']) api.liveTermApply(body(id).b, {id});
  assert.equal(streams.length, 4);
  api.liveTermApply(body('t_e').b, {id: 't_e'});
  assert.equal(streams.length, 4, 'no fifth stream');
  assert.deepEqual(JSON.parse(JSON.stringify(made[4].got)), [['show', 'held']]);
});

test('ORCH-4294: a stream the server refuses (503) shows the error state, not a silent loading box', () => {
  const {api, made, streams} = load();
  api.liveTermApply(body('t_a').b, {id: 't_a'});
  streams[0].readyState = 2;
  streams[0].onerror();
  assert.deepEqual(JSON.parse(JSON.stringify(made[0].got)).pop(), ['show', 'error']);
});

// ORCH-7015: the terminal of one command ends with it: typing off and the box size are not sent after its end
// (the server answered 409, an error on the page each time).
test('a terminal that ended gets no typing-off and no size any more', async () => {
  const {api, made, streams, posts} = load();
  const {b} = body('t_card01', {dataset: {liveKind: 'terminal'}});
  api.liveTermApply(b, null);
  streams[0].emit('hello', '{"typing_allowed":true,"page":"p1"}');
  await made[0].o.onSize({cols: 80, rows: 20});
  assert.equal(posts.length, 1);
  made[0].end = () => made[0].o.onTyping(false);  // as the kit: the end turns typing off
  streams[0].emit('end', '{"state":"none"}');
  await made[0].o.onSize({cols: 90, rows: 20});
  assert.equal(posts.length, 1);
});
