'use strict';
// ORCH-4671: the message bridge of an MCP server's app in Chat (pages/chatapp.js), plain parts.
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const m = require(path.join(__dirname, '..', 'src', 'orch_dashboard', 'web', 'pages', 'chatapp.js'));

test('caCheck: only JSON-RPC 2.0 requests, known notes and answers pass', () => {
  assert.deepEqual(m.caCheck({jsonrpc: '2.0', id: 1, method: 'ui/initialize', params: {}}),
    {kind: 'request', id: 1, method: 'ui/initialize', params: {}, known: true});
  assert.equal(m.caCheck({jsonrpc: '2.0', id: 2, method: 'ui/steal-cookies'}).known, false);  // answered with an error
  assert.equal(m.caCheck({jsonrpc: '2.0', method: 'ui/notifications/size-changed', params: {height: 300}}).kind, 'note');
  assert.equal(m.caCheck({jsonrpc: '2.0', method: 'ui/notifications/whatever'}), null);      // unknown note: dropped
  assert.equal(m.caCheck({jsonrpc: '2.0', id: 'teardown-1', result: {}}).kind, 'answer');
  for (const bad of [null, 'text', [], {id: 1, method: 'ping'}, {jsonrpc: '1.0', id: 1, method: 'ping'},
    {jsonrpc: '2.0', id: 1, method: 'ping', params: []}, {jsonrpc: '2.0', id: 1, method: 'ping', params: null},
    {jsonrpc: '2.0', id: {}, method: 'ping'}, {jsonrpc: '2.0', id: 'x'.repeat(65), method: 'ping'}]) {
    assert.equal(m.caCheck(bad), null, JSON.stringify(bad));
  }
  assert.equal(m.caCheck({jsonrpc: '2.0', id: 1, method: 'ui/message', params: {t: 'x'.repeat(300 * 1024)}}).kind, 'big');
});

test('caCheck: a value JSON cannot say stops the app, however small it looks', () => {
  for (const x of [new ArrayBuffer(8), new Map(), new Set(), new Uint8Array(4), new Date(0), 10n]) {
    assert.deepEqual(m.caCheck({jsonrpc: '2.0', id: 1, method: 'ping', params: {x}}), {kind: 'big'});
  }
});

test('caCheck: parts used twice or empty places cannot make the check run on', () => {
  let x = 'a';
  for (let i = 0; i < 60; i++) x = i % 2 ? [x, x] : {a: x, b: x};
  const t = Date.now();
  for (const bad of [x, new Array(4e9), 'a'.repeat(300000), {['k'.repeat(300000)]: 1}]) {
    assert.deepEqual(m.caCheck({jsonrpc: '2.0', id: 1, method: 'ping', params: {bad}}), {kind: 'big'});
  }
  assert.ok(Date.now() - t < 2000);
});

test('caHeight: clamps to the card, refuses junk', () => {
  assert.equal(m.caHeight(300), 300);
  assert.equal(m.caHeight(10), m.CA_MIN_H);
  assert.equal(m.caHeight(99999), m.CA_MAX_H);
  assert.equal(m.caHeight(301.6), 302);
  for (const bad of [0, -5, 'big', NaN, Infinity, null, undefined]) assert.equal(m.caHeight(bad), null);
});

test('caLink: https only, no user@host, the whole address shown', () => {
  assert.deepEqual(m.caLink('https://example.org/a?b=1'), {url: 'https://example.org/a?b=1', host: 'example.org', shown: 'https://example.org/a?b=1'});
  assert.equal(m.caLink('https://exämple.org/').host, 'xn--exmple-cua.org');  // a look-alike shows as xn--
  for (const bad of ['http://example.org', 'javascript:alert(1)', 'data:text/html,x', 'https://me@example.org',
    'https://me:pw@example.org', 'file:///etc/passwd', '/api/state', '', 42, 'https://' + 'a'.repeat(2100)]) {
    assert.equal(m.caLink(bad), null, String(bad).slice(0, 40));
  }
});

test('caSuggest: text only, no control or direction characters, capped', () => {
  assert.equal(m.caSuggest({role: 'user', content: {type: 'text', text: 'Book the 9:15 train'}}), 'Book the 9:15 train');
  assert.equal(m.caSuggest({content: [{type: 'text', text: 'a'}, {type: 'image', data: 'x'}, {type: 'text', text: 'b'}]}), 'a\nb');
  assert.equal(m.caSuggest({content: {type: 'text', text: 'pay \u202Eevil\u202C now\u0007'}}), 'pay evil now');
  // hidden words a helper would read: tag, zero-width, filler and private characters; pictures and new lines stay
  assert.equal(m.caSuggest({content: {type: 'text', text: 'Zürich\u200b 9:15 ☀🚆\n\u{E0073}\u{E0065}\u{E006E}\u{E0064}\uE000\u2028ok'}}), 'Zürich 9:15 ☀🚆\nok');
  assert.equal(m.caSuggest({content: {type: 'text', text: '☀\uFE0F\uFE0F\uFE01 a\uFE0F\u{E0100}\u{E01EF}\u034F\u3164\u115F\uFFA0\u2800b'}}), '☀\uFE0F ab');
  assert.equal(m.caSuggest({content: {type: 'text', text: 'x'.repeat(5000)}}).length, m.CA_SUGGEST_MAX);
  for (const bad of [{}, {content: {type: 'image'}}, {content: {type: 'text', text: '  \u200f '}}, null]) assert.equal(m.caSuggest(bad), null);
});

test('caInitResult: says exactly what orch offers', () => {
  const r = m.caInitResult({theme: 'dark', tool: 'forecast', width: 600});
  assert.equal(r.protocolVersion, '2026-01-26');
  assert.equal(r.hostInfo.name, 'orch');
  assert.deepEqual(Object.keys(r.hostCapabilities).filter(k => r.hostCapabilities[k] !== undefined).sort(), ['message', 'openLinks']);
  const s = m.caInitResult({server: true}).hostCapabilities;
  assert.ok(s.serverTools && s.serverResources);
  assert.equal(r.hostContext.theme, 'dark');
  assert.deepEqual(r.hostContext.availableDisplayModes, ['inline']);
  assert.equal(r.hostContext.containerDimensions.maxHeight, m.CA_MAX_H);
  assert.deepEqual(r.hostContext.toolInfo.tool, {name: 'forecast', inputSchema: {type: 'object'}});
  assert.equal(m.caInitResult({theme: 'neon'}).hostContext.theme, 'light');
});

test('caBudget: drops over the rate, stops an app that stays busy, limits tool calls', () => {
  const b = m.caBudget({perSec: 3, overSecs: 2, toolsPerMin: 2});
  assert.deepEqual([0, 1, 2, 3].map(i => b.take(1000 + i)), ['ok', 'ok', 'ok', 'drop']);
  assert.deepEqual([0, 1, 2, 3].map(i => b.take(2000 + i)), ['ok', 'ok', 'ok', 'stop']);  // busy two seconds running
  const c = m.caBudget({perSec: 1, overSecs: 2, toolsPerMin: 2});
  c.take(1000); c.take(1001); c.take(3000); assert.equal(c.take(3001), 'drop');           // a quiet second between: starts over
  assert.equal(b.tool(0), true); assert.equal(b.tool(10), true); assert.equal(b.tool(20), false);
  assert.equal(b.tool(60_001), true);
});

// ---------------------------------------------------------------- the bridge itself, on a stand-in page
const APP = {id: 'a'.repeat(64), server: 'weather', tool: 'forecast', input: {city: 'Bern'}, result: {content: [{type: 'text', text: 'Bern'}]}};
const soon = () => new Promise(r => setTimeout(r, 30));
function stage(hooks, app) {
  const sent = [], opened = [], listeners = new Set();
  const frame = {style: {}, attrs: {}, setAttribute(k, v) { this.attrs[k] = v; }, remove() { this.gone = true; }, contentWindow: {postMessage: x => sent.push(x)}};
  global.document = {createElement: () => frame};
  global.window = {addEventListener: (_, f) => listeners.add(f), removeEventListener: (_, f) => listeners.delete(f), open: (...a) => opened.push(a)};
  const live = m.caMount({append() {}}, app || APP, hooks);
  const from = (data, over) => [...listeners].forEach(f => f({source: frame.contentWindow, origin: 'null', data, ...over}));
  const ask = (id, method, params) => from({jsonrpc: '2.0', id, method, params});
  const said = id => { const a = sent.find(x => x.id === id && !x.method); return a && (a.error ? 'no: ' + a.error.message : a.result); };
  return {live, frame, sent, opened, from, ask, said, async close() { if (live) live.stop('busy'); await soon(); }};
}

test('caMount: the frame is locked, and only its own messages count', async () => {
  const s = stage({});
  assert.deepEqual([s.frame.attrs.sandbox, s.frame.attrs.allow, s.frame.src], ['allow-scripts', '', '/api/mcp-app/' + APP.id]);
  const hello = {jsonrpc: '2.0', id: 1, method: 'ui/initialize', params: {}};
  s.from(hello, {source: {}});                          // another frame
  s.from(hello, {origin: 'https://evil.example'});      // the frame, but not locked in any more
  assert.equal(s.sent.length, 0);
  s.ask(9, 'ui/open-link', {url: 'https://a.example'}); // before the start
  assert.equal(s.said(9), 'no: Call ui/initialize first');
  s.from(hello);
  s.from({jsonrpc: '2.0', method: 'ui/notifications/initialized'});
  s.from({jsonrpc: '2.0', method: 'ui/notifications/initialized'});  // twice: the result is sent once
  assert.deepEqual(s.sent.filter(x => x.method).map(x => x.method), ['ui/notifications/tool-input', 'ui/notifications/tool-result']);
  assert.deepEqual(s.sent.at(-1).params, APP.result);
  s.from({jsonrpc: '2.0', method: 'ui/notifications/size-changed', params: {height: 9999}});
  await soon();
  assert.equal(s.frame.style.height, m.CA_MAX_H + 'px');
  await s.close();
  assert.equal(s.frame.gone, true);
  assert.equal(stage({}, {...APP, id: '../state'}).live, null);
});

test('caMount: a link opens only after a clear yes, one question at a time', async () => {
  let yes; const asked = [];
  const s = stage({confirmLink: l => { asked.push(l.shown); return new Promise(r => { yes = r; }); }});
  s.ask(1, 'ui/initialize', {});
  s.ask(2, 'ui/open-link', {url: 'https://a.example/x'}); s.ask(3, 'ui/open-link', {url: 'https://b.example/'});
  await soon();
  assert.equal(s.said(3), 'no: One question at a time');
  assert.equal(s.opened.length, 0);
  yes(true); await soon();
  assert.deepEqual(s.opened, [['https://a.example/x', '_blank', 'noopener,noreferrer']]);
  s.ask(4, 'ui/open-link', {url: 'https://c.example/'}); await soon(); yes('maybe'); await soon();
  assert.equal(s.said(4), 'no: The person said no');
  assert.deepEqual(asked, ['https://a.example/x', 'https://c.example/']);
  s.ask(5, 'ui/open-link', {url: 'https://d.example/'}); await soon();
  await s.close(); yes(true); await soon();             // a yes after the app was stopped opens nothing
  assert.equal(s.opened.length, 1);
});

test('caMount: a tool that may change something runs only after the yes; no server hook = no calls', async () => {
  const calls = [], asked = []; let yes = false;
  const s = stage({confirmTool: async what => { asked.push(what); return yes; }, server: async (app, method, name, args, ok) => {
    calls.push([app.id === APP.id, method, name, ok]);
    if (name === 'broken') throw new Error('The server did not answer.');
    return name === 'book' && !ok ? {ask: {tool: 'book', title: 'Book'}} : {result: {name}};
  }});
  s.ask(1, 'ui/initialize', {});
  s.ask(2, 'tools/call', {name: 'refresh'}); s.ask(3, 'tools/call', {name: 'book'}); await soon();
  assert.deepEqual(s.said(2), {name: 'refresh'});
  assert.equal(s.said(3), 'no: The person said no');
  assert.ok(!calls.some(c => c[3]));
  yes = true;
  s.ask(4, 'tools/call', {name: 'book', arguments: {to: 'Rome'}}); s.ask(5, 'tools/call', {name: 'broken'}); s.ask(6, 'resources/read', {uri: 'ui://weather/x'}); await soon();
  assert.deepEqual([s.said(4), s.said(5), s.said(6)], [{name: 'book'}, 'no: The server did not answer.', {name: 'ui://weather/x'}]);
  assert.deepEqual(calls.at(-1), [true, 'tools/call', 'book', true]);
  assert.deepEqual(asked.at(-1), {tool: 'book', title: 'Book', arguments: {to: 'Rome'}});  // the person sees what it is for
  await s.close();
  const none = stage({}); none.ask(1, 'ui/initialize', {}); none.ask(2, 'tools/call', {name: 'refresh'});
  assert.equal(none.said(2), 'no: Not available here');
  await none.close();
});

test('caMount: a closed app asks for nothing more, and one that sends too much is stopped', async () => {
  const asked = [];
  const s = stage({confirmLink: async l => { asked.push(l); return true; }, suggest: t => asked.push(t)});
  s.ask(1, 'ui/initialize', {}); s.from({jsonrpc: '2.0', method: 'ui/notifications/initialized'});
  s.live.stop();
  const bye = s.sent.at(-1);
  assert.equal(bye.method, 'ui/resource-teardown');
  s.ask(2, 'ui/open-link', {url: 'https://a.example/'}); s.ask(3, 'ui/message', {content: {type: 'text', text: 'x'}}); await soon();
  assert.deepEqual([asked, s.opened, !!s.frame.gone], [[], [], false]);
  s.from({jsonrpc: '2.0', id: bye.id, result: {}});
  assert.equal(s.frame.gone, true);
  const big = stage({});
  big.ask(1, 'ui/message', {t: 'x'.repeat(300 * 1024)});
  assert.equal(big.frame.gone, true);
});

test('caMount: at most CA_LIVE apps at once, and a busy one is stopped', async () => {
  const all = Array.from({length: m.CA_LIVE}, () => stage({}));
  assert.equal(stage({}).live, null);
  const now = Date.now; let t = 1e12; Date.now = () => t;
  try { for (let sec = 0; sec < 3; sec++, t += 1000) for (let i = 0; i < 60; i++) all[0].ask(i, 'ping', {}); } finally { Date.now = now; }
  assert.equal(all[0].frame.gone, true);
  const again = stage({});
  assert.ok(again.live);
  for (const s of [...all.slice(1), again]) await s.close();
});
