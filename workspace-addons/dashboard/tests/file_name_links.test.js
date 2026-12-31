// ORCH-3940: a file of the ticket named in plain text (the summary, a message) is a link that opens the file.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/ticket.js'), 'utf8');
const start = src.indexOf('const PROOF_MARK'), end = src.indexOf('// One local format for every time on the ticket page');

function ctx(files, snapshot = false) {
  const opened = [];
  const h = (tag, attrs, ...children) => ({tag, attrs, children:children.flat(Infinity).filter(c => c != null), on:{}, addEventListener(ev, fn) { this.on[ev] = fn; }});
  const c = vm.createContext({h, array:v => Array.isArray(v) ? v : [], clean:v => v, snapshot, tickets:() => [],
    resultFiles:() => files, fileUrl:(tid, kind, name) => `/api/file?t=${tid}&k=${kind}&n=${name}`,
    previewFile:(...a) => opened.push(a)});
  vm.runInContext(src.slice(start, end), c);
  return {c, opened};
}
const links = out => typeof out === 'string' ? [] : out.filter(n => typeof n !== 'string');
const page = {kind:'artifacts', file:{name:'overview-dis-3478-2026-12-11.html'}};

test('the summary names the result page: it becomes a link that opens it', () => {
  const {c, opened} = ctx([page]);
  const out = c.linkRefs({id:'t_1'}, 'Overview page added (overview-dis-3478-2026-12-11.html): what was checked.');
  assert.equal(links(out).length, 1);
  const a = links(out)[0];
  assert.equal(a.attrs.href, '/api/file?t=t_1&k=artifacts&n=overview-dis-3478-2026-12-11.html');
  assert.equal(out.filter(x => typeof x === 'string').join('') + a.children.join(''), 'Overview page added (): what was checked.overview-dis-3478-2026-12-11.html');
  let prevented = false;
  a.on.click({preventDefault:() => { prevented = true; }, button:0});
  assert.ok(prevented);
  assert.deepEqual(opened.map(a => Array.from(a)), [['t_1', 'artifacts', 'overview-dis-3478-2026-12-11.html']]);
});

test('any type links, a name at the end of a sentence too; the longer name wins', () => {
  const {c} = ctx([{kind:'artifacts', file:{name:'data.zip'}}, {kind:'evidence', file:{name:'a.csv'}}, {kind:'evidence', file:{name:'a.csv-2.csv'}}]);
  const out = c.linkRefs({id:'t_1'}, 'See data.zip and a.csv-2.csv. Also a.csv.');
  assert.deepEqual(Array.from(links(out), a => a.children[0]), ['data.zip', 'a.csv-2.csv', 'a.csv']);
});

test('a name inside a longer word or path, an unknown name and a saved copy stay plain text', () => {
  const {c} = ctx([page, {kind:'artifacts', file:{name:'x.md'}}]);
  assert.equal(links(c.linkRefs({id:'t_1'}, 'old-overview-dis-3478-2026-12-11.html, box.md, src/x.md, other.html')).length, 0);
  const saved = ctx([page], true).c;
  assert.equal(links(saved.linkRefs({id:'t_1'}, 'overview-dis-3478-2026-12-11.html')).length, 0);
});

test('#123 links still work beside a file name', () => {
  const {c} = ctx([page]);
  const t = {id:'t_1', refs:[{url:'https://github.com/o/r/pull/141'}]};
  const out = c.linkRefs(t, 'PR #141 and overview-dis-3478-2026-12-11.html');
  assert.deepEqual(Array.from(links(out), a => a.attrs.href), ['https://github.com/o/r/pull/141', '/api/file?t=t_1&k=artifacts&n=overview-dis-3478-2026-12-11.html']);
});

test('review points: names glued together and names without a type stay plain; nothing matched gives the text back', () => {
  const {c} = ctx([page, {kind:'artifacts', file:{name:'todo'}}, {kind:'artifacts', file:{name:'a.txt'}}]);
  assert.equal(links(c.linkRefs({id:'t_1'}, 'a.txta.txt and -a.txt-a.txt')).length, 0);
  assert.equal(c.linkRefs({id:'t_1'}, 'the todo list is long'), 'the todo list is long');
  assert.equal(ctx([]).c.linkRefs({id:'t_1'}, 'plain words'), 'plain words');
  const two = c.linkRefs({id:'t_1'}, 'a.txt, a.txt');
  assert.equal(links(two).length, 2);
});
