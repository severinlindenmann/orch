'use strict';
// ORCH-697: a ticket's results as the 16 result widgets, from one place (pages/results-feed.js) for wall tiles, the
// session chat and the ticket page. The demo ticket of the click-through (e2e/focus_d/widgets_ticket.json) has every kind.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const ROOT = path.join(__dirname, '..', '..', '..');
const WEB = path.join(__dirname, '..', 'src', 'orch_dashboard', 'web');
const KIT = path.join(ROOT, 'workspace', 'src', 'orch_ui', 'static');
// the style guide's kind picker (kit/results.js), loaded the way the page loads it
const win = {};
vm.runInNewContext(fs.readFileSync(path.join(KIT, 'results.js'), 'utf8'), {window: win, document: {}, location: {href: 'http://127.0.0.1/'}, URL});
global.window = win;
const F = require(path.join(WEB, 'pages', 'results-feed.js'));
const DEMO = JSON.parse(fs.readFileSync(path.join(ROOT, 'e2e', 'focus_d', 'widgets_ticket.json'), 'utf8'));
const listing = {available: true, files: Object.keys(DEMO.files).map((name, i) => ({name, size: 1000 + i, mtime: '2026-11-19T14:0' + (i % 10) + ':00Z'}))};
// what /api/file would answer for a text file of the demo ticket
const textOf = name => {
  const f = DEMO.files[name];
  return f.text !== undefined ? f.text : fs.readFileSync(path.join(KIT, 'samples', f.sample), 'utf8');
};
const read = it => it.state !== 'loading' ? it
  : it.type === 'archive' ? F.resultsWith(it, {info: {entries: [{name: 'sample-notes.md', size: 130}], count: 2}})
    : it.type === 'pdf' ? F.resultsWith(it, {info: {pages: 1}})
      : F.resultsWith(it, {text: textOf(it.src0.name)});

test('the demo ticket gives every one of the 16 widget kinds from its files, evidence and links', () => {
  const items = F.resultsItems(DEMO.ticket, listing).map(read);
  const kinds = new Set(items.map(it => it.type));
  const all = Array.from(win.UI.result.TYPES, t => t.id);
  assert.equal(all.length, 16);
  assert.deepEqual(all.filter(k => !kinds.has(k)), [], 'every kind is there');
  const by = k => items.find(it => it.type === k);
  assert.equal(by('chart').name, 'Uploads by day');
  assert.deepEqual(by('chart').values, [41, 56, 38, 72, 88, 12, 9]);
  assert.equal(by('chart').meta, 'Chart · 7 values');
  assert.deepEqual(by('change').files, [['attach.py', 3, 1]]);
  assert.equal(by('change').meta, 'Change · 1 file');
  assert.equal(by('archive').meta, 'Archive · 2 files');
  assert.equal(by('pdf').meta, 'PDF · 1 page');
  assert.equal(by('table').meta, 'Table · 3 rows');
  const pr = by('pr');
  assert.equal(pr.name, 'Pull request 1309');
  assert.equal(pr.status, 'draft');
  assert.equal(pr.title, 'Files can be dropped on a ticket');
  assert.equal(by('link').name, 'Notes on phone widths');
  assert.equal(by('picture').src, '/api/file?t=t_widget16&k=artifacts&n=home-390.svg');
  assert.equal(by('picture').alt, 'Home at phone width');
  assert.equal(by('page').src, '/view/t_widget16/artifacts/phone-widths.html');
  assert.ok(by('file').download.endsWith('&dl=1'));
});

test('a check run is a text result: what ran, its last lines and passed or failed', () => {
  const items = F.resultsItems(DEMO.ticket, listing);
  const run = items.find(it => it.key.startsWith('run:'));
  assert.equal(run.type, 'text');
  assert.match(run.meta, /^Check passed/);
  assert.match(run.text, /^\$ node --test tests\/attach\.test\.js\n/);
  assert.match(run.text, /Check passed$/);
  assert.equal(run.step, 'c1');
  const failed = F.resultsItems({id: 't_abcdef', checklist: [{id: 'c1', evidence: [{type: 'command', ref: 'pytest -q', exit: 2, at: '2026-11-19T10:00:00Z'}]}]}, null);
  assert.equal(failed[0].meta.split(' · ')[0], 'Check failed (exit 2)');
});

test('each result knows the step that made it, so the chat shows it inside that step\'s message', () => {
  const items = F.resultsItems(DEMO.ticket, listing);
  const c1 = items.filter(it => it.step === 'c1').map(it => it.type).sort();
  assert.deepEqual(c1, ['md', 'pr', 'text']);
  const c2 = items.filter(it => it.step === 'c2').map(it => it.type).sort();
  assert.deepEqual(c2, ['link', 'page', 'picture', 'video']);
  assert.ok(items.filter(it => !it.step).every(it => it.key.startsWith('artifacts:')), 'only files no step proved have no step');
});

test('files, pull requests and links show once each, pull requests and links after the files', () => {
  const items = F.resultsItems(DEMO.ticket, listing);
  const keys = items.map(it => it.key);
  assert.equal(new Set(keys).size, keys.length);
  assert.equal(items.filter(it => it.type === 'pr').length, 1);
  const firstPr = items.findIndex(it => it.type === 'pr'), firstLink = items.findIndex(it => it.type === 'link');
  assert.ok(items.slice(0, firstPr).every(it => !['pr', 'link'].includes(it.type)));
  assert.ok(firstLink > firstPr);
});

test('files the person attached themselves are not results; files of other tickets or outside the folders never show', () => {
  const t = {id: 't_abcdef', history: [{by: 'human:demo', text: 'Attached sketch.png'}, {by: 'agent:claude', text: 'Attached plan.md'}],
    checklist: [{id: 'c1', evidence: [{type: 'file', ref: '.orch/tickets/t_other1/artifacts/x.png'}, {type: 'file', ref: '.orch/tickets/t_abcdef/../secrets/k.txt'},
      {type: 'file', ref: 'src/app.py'}, {type: 'file', ref: '.orch/tickets/t_abcdef/evidence/shot.png'}]}]};
  const items = F.resultsItems(t, {files: [{name: 'sketch.png', size: 3}, {name: 'plan.md', size: 4}]});
  assert.deepEqual(items.map(it => it.name), ['plan.md', 'shot.png']);
  assert.equal(items[1].src, '/api/file?t=t_abcdef&k=evidence&n=shot.png');
});

test('a GitHub issue link says GitHub issue, a plain address a link, never a script address', () => {
  assert.equal(F.resultsLinkItem('https://github.com/o/r/issues/7').name, 'GitHub issue 7');
  assert.equal(F.resultsLinkItem('https://example.com/a').type, 'link');
  const t = {id: 't_abcdef', refs: [{kind: 'url', url: 'javascript:alert(1)'}, {url: 'data:text/html,x'}, {kind: 'url', url: ' javascript:alert(1)//http://x.example.com'}],
    checklist: [{id: 'c1', evidence: [{type: 'url', ref: 'javascript:alert(1)'}, {type: 'url', ref: 'file:///etc/hosts'}, {type: 'pr', ref: 'vbscript:x'}]}]};
  assert.deepEqual(F.resultsItems(t, null), [], 'only web addresses');
});

test('ORCH-5078: an http preview link of a ticket or a step is a result that opens, like an https one', () => {
  const t = {id: 't_abcdef', refs: [{kind: 'url', url: 'http://preview.example.com:8765/a', title: 'Draft A'}, {kind: 'url', url: 'https://example.com/b'}],
    checklist: [{id: 'c1', evidence: [{type: 'url', ref: 'http://preview.example.com:8766/'}, {type: 'url', ref: 'http://preview.example.com:8765/a'}]}]};
  const items = F.resultsItems(t, null);
  assert.deepEqual(items.map(it => [it.type, it.name, it.href, it.step]), [
    ['link', 'preview.example.com:8766', 'http://preview.example.com:8766/', 'c1'],
    ['link', 'Draft A', 'http://preview.example.com:8765/a', 'c1'],
    ['link', 'example.com', 'https://example.com/b', undefined]]);
});

// The dashboard's own address is stood in for; places.js says what a local address is.
const localItems = (origin, refs) => {
  Object.assign(globalThis, {OrchPlaces: require(path.join(WEB, 'places.js')), location: {origin}});
  try { return F.resultsItems({id: 't_abcdef', refs, checklist: []}, null); } finally { delete globalThis.OrchPlaces; delete globalThis.location; }
};
const LOCAL = [{kind: 'url', url: 'http://127.0.0.1:8765/draft'}, {kind: 'url', url: 'http://localhost:5173/', title: 'New page'}];

test('ORCH-5078: a local page opens only when the dashboard is open on the workspace\'s own computer (rule of ORCH-4849)', () => {
  for (const origin of ['http://127.0.0.1:8787', 'http://localhost:8787']) {
    assert.deepEqual(localItems(origin, LOCAL).map(it => [it.href, !!it.plain]), [[LOCAL[0].url, false], [LOCAL[1].url, false]], origin);
  }
  for (const origin of ['https://orch.example.org', 'http://192.168.1.20:8787']) {
    const items = localItems(origin, [...LOCAL, {kind: 'url', url: 'http://preview.example.com/'}]);
    assert.deepEqual(items.map(it => [it.name, it.meta, it.href, !!it.plain]), [
      ['127.0.0.1:8765/draft', 'Runs on the workspace\'s computer', undefined, true],
      ['New page', 'localhost:5173 · Runs on the workspace\'s computer', undefined, true],
      ['preview.example.com', 'preview.example.com', 'http://preview.example.com/', false]], origin);
  }
});

test('a JSON file is a chart only when it has labels and numbers of the same length; else it stays data', () => {
  assert.equal(F.resultsChart('{"labels":["a","b"],"values":[1,2]}').values.length, 2);
  assert.equal(F.resultsChart('{"labels":["a"],"values":[1,2]}'), null);
  assert.equal(F.resultsChart('{"labels":["a"],"values":["1"]}'), null);
  assert.equal(F.resultsChart('[1,2]'), null);
  assert.equal(F.resultsChart('not json'), null);
  const it = F.resultsWith({type: 'data', name: 'x.json', state: 'loading'}, {text: '{"a": 1}\n'});
  assert.equal(it.type, 'data');
  assert.equal(it.meta, 'Data · 1 line');
  assert.equal(it.state, undefined);
});

test('too big or unreadable shows the widget\'s own state; a long text keeps its first part', () => {
  assert.equal(F.resultsWith({type: 'text', state: 'loading'}, {error: 'large'}).state, 'large');
  assert.equal(F.resultsWith({type: 'text', state: 'loading'}, {error: 'error'}).state, 'error');
  const long = F.resultsWith({type: 'text', state: 'loading'}, {text: 'x\n'.repeat(200000)});
  assert.equal(long.state, 'large');
  assert.ok(long.text.length <= 256 * 1024);
});

test('plurals read right: 1 line, 2 lines, 1 file, 2 files', () => {
  assert.equal(F.resultsWith({type: 'md', state: 'loading'}, {text: 'one'}).meta, 'Document · 1 line');
  assert.equal(F.resultsWith({type: 'code', state: 'loading'}, {text: 'a\nb\n'}).meta, 'Code · 2 lines');
  assert.equal(F.resultsWith({type: 'archive', state: 'loading'}, {info: {entries: [{name: 'a', size: 1}], count: 1}}).meta, 'Archive · 1 file');
});

test('loaded after the kit renderer and before the pages that use it; the page redraw keeps a filled host', () => {
  const html = fs.readFileSync(path.join(WEB, 'index.html'), 'utf8');
  const at = s => html.indexOf(s);
  assert.ok(at('kit/results.css') > 0 && at('kit/results.js') > 0);
  assert.ok(at('kit/results.js') < at('pages/results-feed.js'));
  for (const page of ['pages/ticket.js', 'pages/livechat.js', 'pages/livewall.js']) assert.ok(at('pages/results-feed.js') < at(page), page);
  const app = fs.readFileSync(path.join(WEB, 'app.js'), 'utf8');
  assert.match(app, /dataset\?\.resultsHost !== undefined/);
  assert.match(app, /resultsFillAll\(document\)/);
  // O-07 (owner, 28 Nov): the ticket Overview lists its result files as rows; the widgets stay in the chat and on the wall
  for (const page of ['livechat.js', 'livewall.js']) assert.match(fs.readFileSync(path.join(WEB, 'pages', page), 'utf8'), /resultsHost\(/, page + ' uses the one shared host');
});

test('no page-local widget: the pages draw results only through UI.result (R4.3)', () => {
  const feed = fs.readFileSync(path.join(WEB, 'pages', 'results-feed.js'), 'utf8');
  assert.match(feed, /UI\.result\(/);
  assert.match(feed, /UI\.resultOverlay\(/);
  assert.doesNotMatch(feed, /innerHTML/);
});

test('a workbook shows its header and rows; only a zip lists its files, other archives are plain files', () => {
  const t = F.resultsWith({type: 'table', state: 'loading'}, {info: {columns: ['Kind', 'Size'], rows: [['Picture', '2 MB']], rowCount: 1}});
  assert.deepEqual(t.rows, [['Kind', 'Size'], ['Picture', '2 MB']]);
  assert.equal(t.meta, 'Table · 1 row');
  const items = F.resultsItems({id: 't_abcdef', checklist: []}, {files: [{name: 'a.tar.gz', size: 9}, {name: 'b.zip', size: 9}]});
  assert.deepEqual(items.map(it => it.type), ['file', 'archive']);
});

test('a change that deletes a file names it; a check run in two steps shows in both steps', () => {
  const del = 'diff --git a/old.txt b/old.txt\n--- a/old.txt\n+++ /dev/null\n@@ -1,2 +0,0 @@\n-a\n-b\n';
  assert.deepEqual(F.resultsDiffFiles(del), [['old.txt', 0, 2]]);
  const run = at => ({type: 'command', ref: 'pytest -q', exit: 0, at});
  const items = F.resultsItems({id: 't_abcdef', checklist: [{id: 'c1', evidence: [run('2026-11-19T10:00:00Z')]}, {id: 'c2', evidence: [run('2026-11-19T11:00:00Z')]}]}, null);
  assert.deepEqual(items.map(it => it.step), ['c1', 'c2']);
});

test('a file preview on a small result card never grows wider than its card (report r-1121-1222-ws-2)', () => {
  // The small card keeps list lines on one row (nowrap); an auto grid column grew to their full width, so the
  // heading ran 739 px wide in a 290 px card at phone width and was cut mid-word.
  const css = fs.readFileSync(path.join(KIT, 'results.css'), 'utf8');
  assert.match(css, /\.result-md\{[^}]*grid-template-columns:minmax\(0,\s*1fr\)/);
});

test('ORCH-1836: a closed JSON row says what is in it (its title), not only "8 keys"', () => {
  const g = win.UI.result.gist;
  assert.equal(g({scenario: 'walk', title: 'Settings overflow', severity: 'annoying', n: 1}), 'Settings overflow · 4 keys');
  assert.equal(g({a: 1, b: '  some   text '}), 'some text · 2 keys');
  assert.equal(g([1, 2, 3]), '3 items');
  assert.match(g({title: 'x'.repeat(200)}), /^x{89}… · 1 key$/);
});

test('ORCH-1836: a file in artifacts/ and in a step\'s evidence/ is one widget, the step joins it', () => {
  const t = {id: 't_abcdef', checklist: [{id: 'c1', evidence: [{type: 'file', ref: '.orch/tickets/t_abcdef/evidence/walk-result.md'}, {type: 'file', ref: '.orch/tickets/t_abcdef/evidence/findings.json'}]}]};
  const ls = {available: true, files: ['walk-result.md', 'findings.json', 'found.json'].map(name => ({name, size: 10, mtime: '2026-11-24T02:00:00Z'}))};
  const items = F.resultsItems(t, ls);
  assert.deepEqual(items.map(it => it.name).sort(), ['findings.json', 'found.json', 'walk-result.md']);
  assert.equal(items.find(it => it.name === 'walk-result.md').step, 'c1');
});
test('a file or pull request cited by two steps belongs to both steps', () => {
  const pr = 'https://github.com/o/r/pull/7';
  const t = {id: 't_abcdef', checklist: [{id: 'c1', evidence: [{type: 'pr', ref: pr}]}, {id: 'c2', evidence: [{type: 'pr', ref: pr}]}]};
  const [it] = F.resultsItems(t, null);
  assert.deepEqual(it.steps, ['c1', 'c2']);
});
test('ORCH-2347: a pull request result takes the live state of its reference, also when the addresses differ in their tail', () => {
  const pr = 'https://github.com/o/r/pull/2984';
  const t = {id: 't_abcdef', refs: [{kind: 'github-pr', url: pr, title: 'Atomic writes', status: 'conflict'}],
    checklist: [{id: 'c1', evidence: [{type: 'pr', ref: pr + '/files'}]}]};
  const items = F.resultsItems(t, null);
  assert.equal(items.length, 1, 'one pull request, one card');
  assert.equal(items[0].status, 'conflict'); assert.equal(items[0].meta, 'Pull request · conflict'); assert.equal(items[0].title, 'Atomic writes');
});
test('ORCH-1836: owner shows the person\'s name for the computer login; time reads as hours', () => {
  const H = require(path.join(WEB, 'helpers.js'));
  assert.equal(H.ownerName('lume', {who: 'Severin', login: 'lume'}), 'Severin');
  assert.equal(H.ownerName('human:lume', {who: 'Severin', login: 'lume'}), 'Severin');
  assert.equal(H.ownerName('Anna', {who: 'Severin', login: 'lume'}), 'Anna');
  assert.equal(H.ownerName('lume', {}), 'lume');
  assert.equal(H.ageWords(1107 * 60), '18 h');
  assert.equal(H.ageWords(5 * 60), '5 min');
  assert.equal(H.ageWords(3 * 86400), '3 days');
  assert.equal(H.ageWords(undefined), '');
});

test('ORCH-2271: a wall tile reads only the result it shows; the ticket page reads them all', async () => {
  const asked = [];
  const answer = url => url.startsWith('/api/artifacts/') ? {ok: true, status: 200, json: async () => listing}
    : {ok: true, status: 200, text: async () => 'some text', json: async () => ({pages: 1, entries: [], count: 0})};
  const before = global.fetch;
  global.fetch = async url => { asked.push(url); return answer(url); };
  try {
    const t = {...DEMO.ticket, id: 't_tile' + Date.now().toString(36).slice(-6)};
    // the last list resultsLoad hands over once every read it started has answered
    const run = max => new Promise(done => { let last = null; F.resultsLoad(t, list => { last = list; }, false, max); setTimeout(() => done(last), 200); });
    const files = () => asked.filter(u => !u.startsWith('/api/artifacts/'));
    const tile = await run(1);
    assert.ok(files().length <= 1, 'at most the one shown result is read: ' + files().join(', '));
    assert.notEqual(F.resultsNewest(tile, 1)[0].state, 'loading', 'the shown result is ready');
    assert.ok(tile.filter(it => it.state === 'loading').length > 3, 'the others wait until the overlay opens');
    asked.length = 0;
    const page = await run(0);
    assert.ok(files().length > 3, 'the ticket page reads every text result');
    assert.equal(page.filter(it => it.state === 'loading').length, 0, 'the ticket page reads every result');
  } finally { global.fetch = before; }
});

test('ORCH-2271: the overlay of a tile opens once per click, also while a hidden file is still on its way', async () => {
  const opened = [], before = global.fetch, beforeOverlay = win.UI.resultOverlay;
  win.UI.resultOverlay = (list, i) => { opened.push(list.map(it => it.state || 'ready')); return null; };
  global.fetch = () => new Promise(() => {});  // a file that never answers
  try {
    const ready = {key: 'a', type: 'text', text: 'ready'};
    const slow = {key: 'b', type: 'text', state: 'loading', src0: {tid: 't_slow01', kind: 'artifacts', name: 'slow' + Date.now() + '.txt'}};
    const one = F.resultsOpenAll([ready, slow], 0), two = F.resultsOpenAll([ready, slow], 0);
    assert.equal(one, two, 'a second click waits for the first');
    await one;
    assert.deepEqual(opened, [['ready', 'loading']], 'opened once, after the wait, the slow file still loading');
    await F.resultsOpenAll([ready], 0);
    assert.equal(opened.length, 2, 'everything read: it opens at once');
  } finally { global.fetch = before; win.UI.resultOverlay = beforeOverlay; }
});

test('ORCH-3342: a second evidence copy (codeword-2.md) is named after the file in the folder', () => {
  const t = {id: 't_abcdef', checklist: [
    {id: 'c1', text: 'Write it', evidence: [{type: 'file', ref: '.orch/tickets/t_abcdef/evidence/codeword.md', source: 'codeword.md', at: '2026-12-06T21:09:00Z'}]},
    {id: 'c2', text: 'Add a line', evidence: [{type: 'file', ref: '.orch/tickets/t_abcdef/evidence/codeword-2.md', source: 'notes/codeword.md', at: '2026-12-06T21:17:00Z'}]},
    {id: 'c3', text: 'Old', evidence: [{type: 'file', ref: '.orch/tickets/t_abcdef/evidence/old-3.md', at: '2026-12-06T21:18:00Z'}]}]};
  const items = F.resultsItems(t, {available: true, files: []});
  const copy = items.find(it => it.src0 && it.src0.name === 'codeword-2.md');
  assert.equal(copy.name, 'codeword.md');
  assert.equal(copy.src0.name, 'codeword-2.md', 'it still opens the saved copy');
  assert.equal(items.find(it => it.src0 && it.src0.name === 'old-3.md').name, 'old-3.md', 'no source: the copy name');
});

test("ORCH-3342: the chat answer's card names the evidence copy after the file in the folder", () => {
  const src = fs.readFileSync(path.join(WEB, 'pages', 'livechat.js'), 'utf8');
  const from = src.indexOf('function liveTalkShownName'), to = src.indexOf('function liveTalkOut');
  const t = {id: 't_abcdef', checklist: [{evidence: [{type: 'file', ref: '.orch/tickets/t_abcdef/evidence/codeword-2.md', source: 'codeword.md'}]}]};
  const ctx = {ticketOf: () => t};
  vm.runInNewContext(src.slice(from, to) + ';this.f = liveTalkShownName;', ctx);
  assert.equal(ctx.f('t_abcdef', 'evidence', 'codeword-2.md'), 'codeword.md');
  assert.equal(ctx.f('t_abcdef', 'evidence', 'other.md'), '');
  assert.equal(ctx.f('t_abcdef', 'artifacts', 'codeword-2.md'), '');
});

test('full test: the name of the +N button starts with what stands on it, so saying it works', () => {
  const src = fs.readFileSync(path.join(WEB, 'pages', 'results-feed.js'), 'utf8');
  assert.match(src, /more\.textContent = '\+' \+ rest \+ ' more';\n\s*more\.setAttribute\('aria-label', '\+' \+ rest \+ ' more, /);
});
