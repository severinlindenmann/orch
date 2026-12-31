// ORCH-6751: when its server does not answer, Files says so with Try again (it showed grey bars for ever), and a file
// that was deleted is called gone, with nothing to open or download.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const src = fs.readFileSync(path.join(__dirname, '../src/orch_files/web/files.js'), 'utf8');
const kit = fs.readFileSync(path.join(__dirname, '../../../workspace/src/orch_ui/static/results.js'), 'utf8');

const cut = (from, to) => src.slice(src.indexOf(from), src.indexOf(to));
function page(api) {
  const ids = {}, timers = [], calls = {n: 0};
  const $ = id => ids[id] || (ids[id] = {hidden: id === '#files-notice', shown: null, replaceChildren(n) { this.shown = n || null; }});
  const S = {loaded: false, status: {}, rev: null};
  const body = `let lastChecked = null, pollTimer = null, inPoll = false, wanted, fastLeft = 0;
    ${cut('  async function poll()', '  async function applyParams()')}
    return {poll, busy: () => inPoll};`;
  const run = new Function('S', '$', 'UI', 'api', 'AbortSignal', 'setTimeout', 'clearTimeout', 'drawNotice', 'loadAll', 'previews', 'applyParams', 'draw', 'drawTree', body)(
    S, $, {state: s => s}, async (...a) => { calls.n++; return api(...a); }, {timeout: ms => ({ms})},
    (f, ms) => timers.push({f, ms}), id => { if (id) timers[id - 1] = null; },
    () => { $('#files').hidden = false; $('#files-notice').replaceChildren(); $('#files-notice').hidden = true; },
    async () => {}, new Map(), async () => {}, async () => {}, () => {});
  return {S, $, timers, calls, ...run, next: () => timers.filter(Boolean)};
}
const refuse = status => () => { throw Object.assign(new Error('no'), {status}); };

test('503: one miss is asked again soon, the second says it with Try again, and it comes back', async () => {
  let answer = refuse(503);
  const p = page((...a) => answer(...a));
  await p.poll();
  assert.equal(p.$('#files-notice').hidden, true);
  assert.equal(p.next()[0].ms, 3000);
  await p.poll();
  const said = p.$('#files-notice').shown;
  assert.equal(p.$('#files').hidden, true);
  assert.match(said.title, /could not be opened/);
  assert.equal(said.action.label, 'Try again');
  answer = async () => ({ready: true, total: 1, rev: 1});
  said.action.onClick();
  await new Promise(r => setImmediate(r));
  assert.equal(p.$('#files').hidden, false);
  assert.equal(p.$('#files-notice').hidden, true);
  assert.equal(p.S.loaded, true);
});

test('no answer at all: said after 5 seconds, while the question still waits', async () => {
  let end;
  const p = page((_path, o) => { assert.ok(o.signal.ms <= 15000); return new Promise((_ok, no) => { end = no; }); });
  const asked = p.poll();
  const slow = p.next()[0];
  assert.equal(slow.ms, 5000);
  slow.f();
  assert.equal(p.$('#files-notice').hidden, false);
  end(Object.assign(new Error('timeout'), {name: 'TimeoutError'}));
  await asked;
  assert.equal(p.next().length, 1);  // it goes on looking by itself
});

test('a page that shows its files keeps them', async () => {
  const p = page(refuse(503));
  p.S.loaded = true;
  await p.poll(); await p.poll();
  assert.notEqual(p.$('#files').hidden, true);
});

test('a file that is not in the list any more is gone; any other failure stays "can’t preview"', async () => {
  const at = src.indexOf('  function getPreview(f)'), body = src.slice(at, src.indexOf('\n  }\n', at) + 4);
  const get = status => new Function('previews', 'api', 'widgetType', `${body}\nreturn getPreview;`)(new Map(), async () => refuse(status)(), k => k)({path: 'a', kind: 'text'});
  assert.equal((await get(404)).state, 'gone');
  assert.equal((await get(503)).state, 'error');
  assert.match(kit, /state === 'gone'.*This file is not there any more\./);
});
