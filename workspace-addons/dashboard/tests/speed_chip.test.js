// Connection speed chip (ORCH-3592, owner picked draft A on ORCH-3572): what speed.js measures and how it words it,
// that off measures and sends nothing, that on pings only while the page is in front, splits the delay with
// Server-Timing, counts what the page sends and receives, and shows it in the chip; and the Settings Debug switch.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const SRC = path.join(__dirname, '../src/orch_dashboard/web/speed.js');
const core = require(SRC);
const code = fs.readFileSync(SRC, 'utf8');

test('colour is the worse of the delay (150 / 500 ms) and the last page load (5 / 10 s)', () => {
  assert.equal(core.level(42, false, 1.8).tone, 'ok');
  assert.equal(core.level(150, false, null).tone, 'ok');
  assert.equal(core.level(151, false, null).tone, 'slow');
  assert.equal(core.level(501, false, null).tone, 'bad');
  assert.equal(core.level(40, false, 5.1).tone, 'slow');   // a quick ping but a slow page still shows
  assert.equal(core.level(40, false, 10.5).tone, 'bad');
  assert.equal(core.level(null, true, 1).tone, 'bad');      // no answer for 10 s
  assert.equal(core.level(null, false, null).tone, 'ok');   // nothing measured yet
});

test('numbers in plain short words', () => {
  assert.equal(core.fmtMs(42.4), '42 ms');
  assert.equal(core.fmtMs(2400), '2.4 s');
  assert.equal(core.fmtMs(null), 'no answer');
  assert.equal(core.fmtBytes(512), '512 B');
  assert.equal(core.fmtBytes(1800), '1.8 KB');
  assert.equal(core.fmtBytes(18000), '18 KB');
  assert.equal(core.fmtBytes(3.4e6), '3.4 MB');
  assert.equal(core.fmtRate(18000), '18 KB/s');
});

test('Server-Timing gives the workspace part; a missing header gives none', () => {
  assert.equal(core.serverMs('app;dur=12.5'), 12.5);
  assert.equal(core.serverMs('proxy;dur=40, app;dur=2.5'), 2.5);  // only ours
  assert.equal(core.serverMs('wait;dur=1.0, json;dur=2.5'), null);
  assert.equal(core.serverMs(null), null);
  assert.equal(core.serverMs('raw;desc="x"'), null);
  assert.equal(core.splitWords({ms:680, server:610}), 'on the way 70 ms · workspace 610 ms');
  assert.equal(core.splitWords({ms:40, server:90}), 'on the way 0 ms · workspace 40 ms');  // never more than the whole
  assert.equal(core.splitWords({ms:40, server:null}), '');
});

test('request sizes: text in UTF-8, files, binary and forms', () => {
  assert.equal(core.bodySize('{"a":1}'), 7);
  assert.equal(core.bodySize('ä'), 2);
  assert.equal(core.bodySize(new Uint8Array(10)), 10);
  assert.equal(core.bodySize(new ArrayBuffer(4)), 4);
  assert.equal(core.bodySize(new Blob(['12345'])), 5);
  assert.equal(core.bodySize(new URLSearchParams({q:'ab'})), 4);
  const form = new FormData(); form.append('k', 'vv'); form.append('f', new Blob(['123']));
  assert.equal(core.bodySize(form), 1 + 2 + 1 + 3);
  assert.equal(core.bodySize(null), 0);
});

test('a file checked again costs a trip and counts; a cached file is 0 bytes', () => {
  assert.deepEqual(core.entryKind({transferSize:300, encodedBodySize:40000}), {bytes:300, again:true, cached:false});
  assert.deepEqual(core.entryKind({transferSize:300, encodedBodySize:40000, responseStatus:304}).again, true);
  assert.deepEqual(core.entryKind({transferSize:0, encodedBodySize:40000}), {bytes:0, again:false, cached:true});
  assert.deepEqual(core.entryKind({transferSize:41000, encodedBodySize:40000}), {bytes:41000, again:false, cached:false});
});

test('the last page load: seconds, its files and the ones checked again; none before the load ends', () => {
  const nav = {startTime:0, loadEventEnd:14200};
  const files = [{startTime:10, transferSize:300, encodedBodySize:9000}, {startTime:20, transferSize:9500, encodedBodySize:9000},
    {startTime:30, transferSize:310, encodedBodySize:7000}, {startTime:20000, transferSize:100, encodedBodySize:100}];
  assert.deepEqual(core.pageLoad(nav, files), {seconds:14.2, files:3, again:2});
  assert.equal(core.pageLoad({startTime:0, loadEventEnd:0}, files), null);
  assert.equal(core.pageLoad(null, files), null);
});

test('where the workspace is, in plain words, never the address', () => {
  assert.equal(core.connectionKind('127.0.0.1'), 'This computer');
  assert.equal(core.connectionKind('localhost'), 'This computer');
  assert.equal(core.connectionKind('[::1]'), 'This computer');
  assert.equal(core.connectionKind('100.92.4.7'), 'Private network');
  assert.equal(core.connectionKind('192.168.1.20'), 'Private network');
  assert.equal(core.connectionKind('ws-orch.internal'), 'Private network');
  assert.equal(core.connectionKind('example.org'), 'Network');
});

test('one plain sentence why', () => {
  const base = {ms:42, server:5, noAnswer:false, load:{seconds:1.8, files:121, again:4}};
  assert.equal(core.lead(base), 'Pages should feel quick.');
  assert.equal(core.title(base), 'Fast');
  assert.equal(core.lead({...base, noAnswer:true, ms:null}), 'The workspace has not answered for 10 seconds.');
  assert.equal(core.title({...base, noAnswer:true, ms:null}), 'No answer');
  assert.match(core.lead({...base, load:{seconds:14.2, files:121, again:118}}), /checking its files again/);
  assert.match(core.lead({...base, load:{seconds:7, files:121, again:3}}), /last page took long/);
  assert.match(core.lead({...base, ms:680, server:610}), /workspace takes a while/);
  assert.match(core.lead({...base, ms:680, server:20}), /Each answer takes a while to arrive/);
  assert.equal(core.title({...base, ms:900}), 'Very slow');
});

test('Copy for a problem report: every number as text', () => {
  const s = {ms:680, server:610, noAnswer:false, load:{seconds:14.2, files:121, again:118}, received:3.4e6, sent:120000,
    rateIn:140000, rateOut:3000, connection:'Private network', requests:214, slowest:{name:'/api/state', ms:2400}, history:[40, null, 680]};
  const t = core.report(s, Date.UTC(2026, 11, 16, 18, 0), 'UA/1');
  for (const want of ['State: Very slow', 'Delay: 680 ms (on the way 70 ms · workspace 610 ms)', 'Last page load: 14.2 s, 121 files, 118 checked again',
    'Data since opened: 3.4 MB received, 120 KB sent', 'Connection: Private network', 'Files and answers: 214',
    'Slowest answer, last minute: /api/state 2.4 s', 'Delay, last 3 pings (ms): 40, -, 680', 'Browser: UA/1', '2026-12-16T18:00:00.000Z'])
    assert.ok(t.includes(want), want + '\n' + t);
});

test('the delay graph fits the box; a missed answer sits at the top', () => {
  assert.equal(core.sparkPoints([0, 50]), '0.0,19.0 60.0,1.0');
  assert.equal(core.sparkPoints([null]), '0.0,0.0');
  assert.equal(core.pathOf('http://h/api/state?have=3'), '/api/state');
});

// ---- the live part on a small fake page ----
function fakeNode(tag) {
  const n = {tag, children:[], attrs:{}, dataset:{}, className:'', textContent:'', hidden:false, open:false, listeners:{},
    appendChild(c) { this.children.push(c); return c; }, replaceChildren(...c) { this.children = c; },
    setAttribute(k, v) { this.attrs[k] = String(v); }, getAttribute(k) { return this.attrs[k]; },
    addEventListener(k, fn) { this.listeners[k] = fn; }, contains() { return false; }, focus() {},
    querySelector(sel) { const all = []; const walk = x => { (x.children || []).forEach(c => { all.push(c); walk(c); }); }; walk(this); return all.find(c => c.tag === sel) || null; }};
  return n;
}
function page({stored = false, visible = 'visible', answer = {ok:true, timing:'app;dur=12.0'}, chip = true} = {}) {
  const calls = [], timers = [], store = {}, observers = [], docListeners = {};
  if (stored) store.orch_speed_chip = '1';
  let clock = 1000;
  const chipEl = chip ? fakeNode('details') : null;
  if (chipEl) chipEl.hidden = true;  // as in index.html
  const doc = {readyState:'complete', visibilityState:visible, getElementById:id => id === 'speed-chip' ? chipEl : null,
    createElement:fakeNode, createElementNS:(_ns, tag) => fakeNode(tag),
    addEventListener:(k, fn) => { docListeners[k] = fn; }, removeEventListener:k => { delete docListeners[k]; }};
  const win = {document:doc, location:{hostname:'127.0.0.1'}, navigator:{userAgent:'UA'},
    localStorage:{getItem:k => store[k] ?? null, setItem:(k, v) => { store[k] = v; }, removeItem:k => { delete store[k]; }},
    performance:{now:() => clock, getEntriesByType:t => t === 'navigation' ? [{startTime:0, loadEventEnd:1800}] : [], setResourceTimingBufferSize:n => calls.push('buffer:' + n)},
    fetch(url, init) {
      calls.push(String(url));
      if (String(url) === '/api/ping') {
        clock += 40;
        if (answer === null) return new Promise(() => {});
        return Promise.resolve({ok:answer.ok, headers:{get:k => k === 'Server-Timing' ? answer.timing : null}});
      }
      return Promise.resolve({ok:true});
    }};
  class PerformanceObserver {
    constructor(fn) { this.fn = fn; observers.push(this); }
    observe(o) { this.opts = o; } disconnect() { this.off = true; }
    feed(list) { this.fn({getEntries:() => list}); }
  }
  const ctx = vm.createContext({window:win, PerformanceObserver, AbortController, TextEncoder, URL, Blob, FormData, URLSearchParams, ArrayBuffer,
    Request:class {}, setTimeout:(fn, ms) => { timers.push({fn, ms}); return timers.length; }, clearTimeout:() => {}});
  vm.runInContext(code.replace(/typeof window !== "undefined" \? window : null/, 'window'), ctx);
  return {win, doc, calls, timers, store, observers, docListeners, chipEl, tick:() => new Promise(r => setImmediate(r)), advance:ms => { clock += ms; }};
}
const plain = v => JSON.parse(JSON.stringify(v));  // values from the page's own realm
const pings = p => p.calls.filter(c => c === '/api/ping').length;

test('off: nothing is measured, nothing is sent, the chip stays hidden; the page fetch only passes through', async () => {
  const p = page();
  await p.tick();
  assert.equal(p.win.OrchSpeed.on(), false);
  assert.equal(pings(p), 0);
  assert.equal(p.observers.length, 0);
  assert.equal(p.timers.length, 0);
  assert.ok(!p.calls.some(c => c.startsWith('buffer:')));
  await p.win.fetch('/api/state', {body:'x'.repeat(100)});
  assert.deepEqual(p.calls, ['/api/state']);
  assert.equal(p.win.OrchSpeed.state().sent, 0);
  assert.equal(p.chipEl.hidden, true);  // never shown
  assert.equal(p.chipEl.children.length, 0);
});

test('the switch is kept for this browser: on starts measuring, off stops and forgets', async () => {
  const p = page();
  p.win.OrchSpeed.set(true);
  assert.equal(p.store.orch_speed_chip, '1');
  assert.equal(p.win.OrchSpeed.on(), true);
  assert.equal(p.observers.length, 1);
  assert.deepEqual(plain(p.observers[0].opts), {type:'resource', buffered:true});
  assert.ok(p.calls.includes('buffer:1000'));
  await p.tick();
  assert.equal(pings(p), 1);
  assert.equal(p.chipEl.hidden, false);
  p.win.OrchSpeed.set(false);
  assert.equal(p.store.orch_speed_chip, undefined);
  assert.equal(p.observers[0].off, true);
  assert.equal(p.chipEl.hidden, true);
  assert.equal(p.win.OrchSpeed.state().history.length, 0);
  assert.equal(p.docListeners.visibilitychange, undefined);
});

test('kept on: a reload starts measuring by itself', async () => {
  const p = page({stored:true});
  await p.tick();
  assert.equal(p.win.OrchSpeed.on(), true);
  assert.equal(pings(p), 1);
});

test('on: real delay with the workspace part, data in and out, and the chip shows it', async () => {
  const p = page({stored:true});
  await p.tick();
  const s = p.win.OrchSpeed.state();
  assert.equal(s.ms, 40);
  assert.equal(s.server, 12);
  assert.deepEqual(plain(s.load), {seconds:1.8, files:0, again:0});
  assert.equal(s.connection, 'This computer');
  p.observers[0].feed([{name:'http://h/api/state?have=1', startTime:3000, responseEnd:1040, duration:900, transferSize:20000, encodedBodySize:19000}]);
  await p.win.fetch('/api/act', {method:'POST', body:'{"op":"x"}'});
  assert.equal(s.received, 20000);
  assert.equal(s.sent, '/api/ping'.length + '/api/act'.length + 10);
  assert.equal(s.requests, 1);
  // the next ping repaints: the chip has its dot, delay and rate, the details their rows
  p.timers.at(-1).fn();
  await p.tick();
  const sum = p.chipEl.children[0], pop = p.chipEl.children[1];
  assert.equal(sum.tag, 'summary');
  assert.equal(sum.children[0].textContent, 'Connection speed: ');
  assert.equal(sum.children[1].textContent, 'Fast, ');
  assert.equal(sum.children[2].className, 'dot ok');
  assert.equal(sum.children[3].textContent, '40 ms');
  assert.match(sum.children[4].textContent, /^· [\d.]+ KB\/s$/);
  assert.equal(p.chipEl.dataset.tone, 'ok');
  assert.equal(pop.attrs.role, 'dialog');
  const words = JSON.stringify(pop, (k, v) => k === 'listeners' ? undefined : v);
  for (const want of ['Fast', 'Pages should feel quick.', 'Delay', 'on the way 28 ms · workspace 12 ms', 'Last page load', '1.8 s',
    'Data since opened', '20 KB received', 'Connection', 'This computer', 'Details', 'Files and answers', 'Slowest answer, last minute', '/api/state',
    'Copy for a problem report'])
    assert.ok(words.includes(want), want);
});

test('the details are built once: a new measurement changes only the words (nothing rebuilt while open)', async () => {
  const p = page({stored:true});
  await p.tick();
  const pop = p.chipEl.children[1];
  p.chipEl.open = true;
  p.timers.at(-1).fn();
  await p.tick();
  assert.equal(p.chipEl.children[1], pop);
});

test('pings every 5 s only while the page is in front', async () => {
  const p = page({stored:true, visible:'hidden'});
  await p.tick();
  assert.equal(pings(p), 0);
  p.doc.visibilityState = 'visible';
  p.docListeners.visibilitychange();
  await p.tick();
  assert.equal(pings(p), 1);
  assert.equal(p.timers.at(-1).ms, 5000);
  p.doc.visibilityState = 'hidden';
  p.timers.at(-1).fn();
  await p.tick();
  assert.equal(pings(p), 1);
});

test('no answer for 10 s: red, "No answer", a gap in the graph', async () => {
  const p = page({stored:true, answer:null});
  await p.tick();
  const wait = p.timers.find(t => t.ms === 10000);
  assert.ok(wait, 'gives up after 10 s');
  wait.fn();
  const s = p.win.OrchSpeed.state();
  assert.equal(s.noAnswer, true);
  assert.deepEqual(plain(s.history), [null]);
  assert.equal(p.chipEl.dataset.tone, 'bad');
  assert.equal(p.chipEl.children[0].children[3].textContent, 'No answer');
});

// ---- Settings > About & updates > Debug ----
const settingsSrc = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/settings.js'), 'utf8');
const debugBlock = settingsSrc.slice(settingsSrc.indexOf('// ---- Debug (ORCH-3592'), settingsSrc.indexOf('// ---- Tools (ORCH-589)'));
function settings({on = false, snapshot = false, speed = true} = {}) {
  const node = (tag, attrs = {}, kids = []) => ({tag, attrs, children:kids.flat(Infinity).filter(c => c != null && c !== false)});
  const sets = [], renders = [];
  const c = vm.createContext({snapshot, render:() => renders.push(1), h:(tag, attrs, ...kids) => node(tag, attrs || {}, kids),
    settingsText:(tag, attrs, v) => node(tag, attrs || {}, [v]),
    window:{OrchSpeed:speed ? {on:() => on, set:v => { sets.push(v); on = v; }} : undefined}});
  vm.runInContext(debugBlock, c);
  return {card:c.debugCard(), sets, renders};
}
const words = n => n == null ? '' : typeof n === 'string' ? n : (n.children || []).map(words).join(' ').replace(/\s+/g, ' ').trim();
const findAll = (n, f) => !n || typeof n !== 'object' ? [] : [...(f(n) ? [n] : []), ...(n.children || []).flatMap(x => findAll(x, f))];

test('Settings Debug card: one switch "Show connection speed in the top bar", kept for this browser', () => {
  const {card, sets, renders} = settings();
  assert.equal(card.attrs['data-key'], 'settings-debug');
  const t = words(card);
  assert.match(t, /^Debug Show connection speed in the top bar /);
  assert.match(t, /Only in this browser\. Off: nothing is measured\./);
  assert.match(t, /Off$/);
  const sw = findAll(card, n => n.attrs && n.attrs.role === 'switch');
  assert.equal(sw.length, 1);
  assert.equal(sw[0].attrs['aria-checked'], false);
  assert.equal(sw[0].attrs['aria-label'], 'Show connection speed in the top bar');
  sw[0].onclick();
  assert.deepEqual(sets, [true]);
  assert.equal(renders.length, 1);
});

test('Settings Debug card: on shows On and turns off with one click; none in a snapshot', () => {
  const {card, sets} = settings({on:true});
  assert.match(words(card), /On$/);
  const sw = findAll(card, n => n.attrs && n.attrs.role === 'switch')[0];
  assert.equal(sw.attrs['aria-checked'], true);
  sw.onclick();
  assert.deepEqual(sets, [false]);
  assert.equal(settings({snapshot:true}).card, null);
  assert.equal(settings({speed:false}).card, null);
});

test('off and on within 10 s: the old ping never counts and no second ping chain starts', async () => {
  const p = page({stored:true, answer:null});
  await p.tick();
  const oldWait = p.timers.find(t => t.ms === 10000);
  p.win.OrchSpeed.set(false);
  assert.ok(p.calls.includes('buffer:250'), 'the browser buffer goes back to its own size');
  p.win.OrchSpeed.set(true);
  const before = p.timers.length;
  oldWait.fn();  // the first ping's give-up fires late
  assert.equal(p.win.OrchSpeed.state().noAnswer, false);
  assert.equal(p.timers.length, before);
});

test('Esc closes the open details', async () => {
  const p = page({stored:true});
  await p.tick();
  p.chipEl.open = true;
  let stopped = false;
  p.chipEl.listeners.keydown({key:'Escape', preventDefault() {}, stopPropagation() { stopped = true; }});
  assert.equal(p.chipEl.open, false);
  assert.ok(stopped);
  assert.equal(p.chipEl.children[0].attrs['aria-haspopup'], 'dialog');
});
