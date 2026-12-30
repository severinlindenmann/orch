'use strict';
// ORCH-6720: the item dialog shows a text file's words, told by its content, not its name.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/inbox.js'), 'utf8');
const h = (tag, attrs = {}, ...kids) => ({tag, attrs, textContent:kids.join('')});

function ctx(fetched) {
  const c = {h, snapshot:false, clean:v => String(v ?? ''), document:{addEventListener() {}}, window:{},
    fetch:async url => { fetched.push(url); return {ok:true, text:async () => '<b>hi</b>\n'}; }};
  vm.createContext(c);
  vm.runInContext(src, c);
  return c;
}
const item = extra => ({id:'m_aaaaaaaaaaaaaaaa', ...extra});
const file = extra => ({name:'file', mime:'text/plain', size:334, here:true, inline:false, ...extra});

test('a text file without an extension shows its words as text', async () => {
  const fetched = [];
  const box = ctx(fetched).inboxFileView(item(), file(), 'file');
  await new Promise(r => setImmediate(r));
  assert.equal(box.tag, 'pre');
  assert.equal(box.textContent, '<b>hi</b>\n');
  assert.deepEqual(fetched, ['/api/inbox/file/m_aaaaaaaaaaaaaaaa/file']);
});

test('what cannot be shown says so and is not fetched', () => {
  const fetched = [], c = ctx(fetched);
  const say = (it, f) => c.inboxFileView(it, f, 'x').textContent;
  assert.equal(say(item(), file({mime:'application/octet-stream'})), 'There is no preview for this kind of file.');
  assert.equal(say(item(), file({size:2 * 1024 * 1024})), 'This file is too large to show here.');
  assert.equal(say(item({secret:true}), file()), 'A password or key may be in this, so it is not shown here.');
  assert.deepEqual(fetched, []);
});

test('a PDF opens in a viewer and a recording gets a player; with a secret, neither', () => {
  const c = ctx([]);
  assert.equal(c.inboxFileView(item(), file({mime:'audio/mp4'}), 'x').tag, 'audio');
  assert.equal(c.inboxFileView(item(), file({mime:'application/pdf'}), 'x').tag, 'div');
  assert.equal(c.inboxFileView(item({secret:true}), file({mime:'application/pdf'}), 'x').tag, 'p');
});
