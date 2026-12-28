// ORCH-6558: a word typed while the page was still loading stayed in the field but was never looked for.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const src = fs.readFileSync(path.join(__dirname, '../src/orch_files/web/files.js'), 'utf8');

async function firstDraw(typed, address) {
  const at = src.indexOf('async function applyParams()'), body = src.slice(at, src.indexOf('\n  }\n', at) + 4);
  const S = {place: 'folder', q: '', groups: []}, q = {value: typed}, drawn = [];
  const run = new Function('S', 'q', 'location', 'PLACES', 'draw', `${body}\nreturn applyParams();`);
  await run(S, q, {search: address}, {}, async () => { drawn.push(S.q); });
  return drawn;
}

test('the first drawing looks for what is in the field already', async () => {
  assert.deepEqual(await firstDraw('offer', ''), ['offer']);
});
test('a search in the address wins; an empty field shows the folder', async () => {
  assert.deepEqual(await firstDraw('offer', '?q=price'), ['price']);
  assert.deepEqual(await firstDraw('', ''), ['']);
});
