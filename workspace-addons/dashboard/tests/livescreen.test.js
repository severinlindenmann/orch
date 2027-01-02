// ORCH-4536: the workspace's one browser in the dashboard (pages/livescreen.js): the pass goes in a header, never in an
// address; the viewer's bytes go up one request at a time and numbered; parts are read however the answer is cut.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const web = path.join(__dirname, '../src/orch_dashboard/web');

global.window = {UI: {}};
global.liveBrowseJSON = s => { try { return JSON.parse(s); } catch { return null; } };
global.browseOn = () => true;
global.browseList = {doc: {screen: {tickets: ['t_abc123'], control: 'helper'}}};
global.h = (tag, props, ...kids) => ({tag, props: props || {}, kids});
let painted = 0;
global.document = {addEventListener: (_t, f) => { global.clicked = f; }};
global.render = () => { painted += 1; };
global.setInterval = (f, ms) => { global.renew = {f, ms}; return 1; };
global.clearInterval = () => {};
const ls = require(path.join(web, 'pages/livescreen.js'));

const part = (kind, body) => { const b = Buffer.from(body), head = Buffer.alloc(5); head[0] = kind; head.writeUInt32BE(b.length, 1); return Buffer.concat([head, b]); };
const tick = () => new Promise(r => setImmediate(r));

function page({refuse} = {}) {
  const calls = [], waiting = [];
  let push;
  const chunks = [], next = () => chunks.length ? Promise.resolve({done: false, value: chunks.shift()}) : new Promise(r => { push = r; });
  global.fetch = async (url, init) => {
    calls.push([url, init]);
    if (refuse === url) return {ok: false, text: async () => 'Only the owner can.'};
    if (url.endsWith('/pass')) return {ok: true, json: async () => ({pass: 'one-time'})};
    if (url.endsWith('/input')) return new Promise(r => waiting.push(() => r({ok: true})));
    if (url.endsWith('/act')) return {ok: true, text: async () => '{}'};
    return {ok: true, body: {getReader: () => ({read: next})}};
  };
  const down = buf => { const v = new Uint8Array(buf); if (push) { const p = push; push = null; p({done: false, value: v}); } else chunks.push(v); };
  return {calls, waiting, down, inputs: () => calls.filter(c => c[0].endsWith('/input')).map(c => JSON.parse(c[1].body))};
}

test('parts are whole however the bytes are cut', () => {
  const all = Buffer.concat([part(0, 'picture'), part(1, '{"type":"beat"}'), part(0, '')]);
  for (const size of [1, 3, 7, 100]) {
    const got = [], read = ls.screenParts((k, b) => got.push([k, Buffer.from(b).toString()]));
    for (let i = 0; i < all.length; i += size) read(new Uint8Array(all.subarray(i, i + size)));
    assert.deepEqual(got, [[0, 'picture'], [1, '{"type":"beat"}'], [0, '']]);
  }
});

test('a view: the pass in a header, input in order, the lease, give back', async () => {
  const p = page(), said = [];
  const link = ls.screenConnect('t_abc123', 'control', true, {picture: b => said.push(Buffer.from(b).toString()), control: c => said.push(c.state), end: d => said.push(d)});
  link.send(new Uint8Array([1]));
  await tick(); await tick();
  assert.deepEqual(JSON.parse(p.calls[0][1].body), {mode: 'control', ticket: 't_abc123', move: true});
  assert.equal(p.calls[1][0], '/api/browse/screen/stream');
  assert.equal(p.calls[1][1].headers['X-Orch-Pass'], 'one-time');
  assert.equal(p.inputs().length, 0, 'nothing goes up before the view has its name');
  p.down(Buffer.concat([part(1, '{"type":"hello","stream":"s1","mode":"control"}'), part(1, '{"type":"control","state":"person","epoch":4}'), part(2, 'pic')]));
  await tick(); await tick();
  assert.deepEqual(said, ['person', 'pic']);
  link.send(new Uint8Array([2])); link.send(new Uint8Array([3]));
  assert.deepEqual(p.inputs(), [{stream: 's1', n: 0, data: 'AQ=='}], 'one at a time');
  p.waiting.shift()(); await tick();
  assert.deepEqual(p.inputs()[1], {stream: 's1', n: 1, data: 'AgM='});
  p.waiting.shift()(); await tick();
  assert.equal(global.renew.ms, ls.SCREEN_RENEW_EVERY);
  global.renew.f();
  assert.deepEqual(p.inputs()[2], {stream: 's1', n: 2, data: ''});
  await link.act('give', 4);
  assert.deepEqual(JSON.parse(p.calls.at(-1)[1].body), {stream: 's1', action: 'give', epoch: 4});
  p.down(part(1, '{"type":"end","why":""}'));
  await tick(); await tick();
  assert.deepEqual(said.at(-1), {why: ''});
});

test('a view that closes takes its last request with it: no refusal in the browser’s log', async () => {
  const p = page();
  const link = ls.screenConnect('t_abc123', 'watch', false, {picture() {}, control() {}, end() {}});
  await tick(); await tick();
  p.down(part(1, '{"type":"hello","stream":"s2","mode":"watch"}'));
  await tick();
  link.send(new Uint8Array([1]));
  const {signal} = p.calls.at(-1)[1];
  assert.equal(signal.aborted, false);
  link.close();
  assert.equal(signal.aborted, true);
});

test('pictures come one to a part, apart from what goes with them', async () => {
  const p = page();
  const got = [];
  const link = ls.screenConnect('t_abc123', 'watch', false, {page: d => got.push(d.front), picture: b => got.push(new TextDecoder().decode(b)), control() {}, end() {}});
  await tick(); await tick();
  p.down(part(1, '{"type":"hello","stream":"s3","mode":"watch"}'));
  p.down(part(2, 'one'));
  p.down(part(2, ''));
  p.down(part(3, '{"front":"A"}'));
  await tick();
  assert.deepEqual(got, ['one', '', 'A']);
  link.close();
});

test('a refusal comes back in its own words', async () => {
  page({refuse: '/api/browse/screen/pass'});
  let why = '';
  ls.screenConnect('t_abc123', 'watch', false, {picture() {}, control() {}, end: d => { why = d.why; }});
  await tick(); await tick();
  assert.equal(why, 'Only the owner can.');
});

test('it shows on the ticket whose helper has a page there; Hide leaves one button', () => {
  assert.equal(ls.screenHost('t_zzz999'), null);
  assert.equal(ls.screenHost('t_abc123').props['data-live-screen'], 't_abc123');
  ls.screenHide('t_abc123', true);
  const b = ls.screenHost('t_abc123').kids[0];
  assert.equal(b.kids[0], 'Watch the browser');
  assert.ok(!Object.keys(b.props).some(k => /^on/i.test(k)), 'h() would make it an inline handler, which the page refuses');
  global.clicked({target:{closest:() => ({dataset:{screenShow:b.props['data-screen-show']}})}});
  assert.equal(ls.screenHost('t_abc123').props['data-live-screen'], 't_abc123');
  assert.equal(painted, 2);
});

test('the page loads the kit part first and no viewer library', () => {
  const html = fs.readFileSync(path.join(web, 'index.html'), 'utf8');
  assert.ok(html.indexOf('kit/screenview.js') < html.indexOf('pages/livescreen.js'));
  assert.ok(!html.includes('novnc'));
  assert.doesNotMatch(fs.readFileSync(path.join(web, 'pages/livescreen.js'), 'utf8'), /'browse'/, 'the page code names no add-on');
});
