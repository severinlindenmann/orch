import test from 'node:test';
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
const require = createRequire(import.meta.url);

// A tiny DOM: enough for results.js to build every widget and the overlay. innerHTML is recorded so a test can
// prove that no result text ever goes in as markup.
const markup = [];
class Node_ {
  constructor(tag) {
    this.tag = tag; this.children = []; this.listeners = {}; this.attrs = {}; this.dataset = {}; this.className = ''; this.hidden = false;
    this._text = ''; this.style = {setProperty(k, v) { this[k] = v; }};
    const self = this;
    this.classList = {
      add: c => { if (!self.className.split(' ').includes(c)) self.className = (self.className + ' ' + c).trim(); },
      remove: c => { self.className = self.className.split(' ').filter(x => x !== c).join(' '); },
      toggle: c => { const on = !self.className.split(' ').includes(c); on ? self.classList.add(c) : self.classList.remove(c); return on; },
      contains: c => self.className.split(' ').includes(c)
    };
    if (tag === 'template') this.content = new Node_('#fragment');
  }
  set innerHTML(v) { markup.push(v); }
  set textContent(v) { this._text = String(v); this.children = []; }
  get textContent() { return this._text + this.children.map(c => c.textContent || '').join(''); }
  append(...c) { this.children.push(...c.map(x => typeof x === 'string' ? text(x) : x)); }
  prepend(...c) { this.children.unshift(...c); }
  replaceChildren(...c) { this.children = []; this.append(...c); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k]; }
  addEventListener(t, f) { (this.listeners[t] ||= []).push(f); }
  fire(t, e) { (this.listeners[t] || []).forEach(f => f(Object.assign({preventDefault() {}, target: this}, e))); }
  click() { this.fire('click'); }
  get lastChild() { return this.children[this.children.length - 1]; }
  get childNodes() { return this.children; }
  get offsetWidth() { return 0; }
  querySelector() { return null; }
  showModal() { this.open = true; }
  close() { this.open = false; this.fire('close'); }
  remove() {}
  focus() {}
  all(pred, out = []) { if (pred(this)) out.push(this); this.children.forEach(c => c.all && c.all(pred, out)); return out; }
  find(cls) { return this.all(n => (n.className || '').split(' ').includes(cls)); }
}
const text = t => ({nodeType: 3, textContent: String(t)});
const body = new Node_('body');
globalThis.document = {createElement: t => new Node_(t), createElementNS: (ns, t) => new Node_(t), createTextNode: text, body};
globalThis.location = {href: 'http://127.0.0.1/'};
globalThis.window = {};
require('../static/results.js');
const UI = globalThis.window.UI;

const ALL = [
  {type: 'md', name: 'n.md', text: '# Title\n- one\n- two'}, {type: 'text', name: 'a.log', text: 'a\nb\nc'},
  {type: 'code', name: 'a.py', text: 'def f():\n    return 1'}, {type: 'data', name: 's.json', text: '{"a":[1,2],"b":{"c":true}}'},
  {type: 'table', name: 'p.csv', text: 'a,b\n1,2\n3,4'}, {type: 'page', name: 'p.html', src: 'p.html'},
  {type: 'pdf', name: 'o.pdf', src: 'o.pdf', pages: 4}, {type: 'picture', name: 'p.png', src: 'p.png'},
  {type: 'video', name: 'v.webm', src: 'v.webm', duration: '0:42'}, {type: 'audio', name: 'a.wav', src: 'a.wav', duration: '1:15'},
  {type: 'chart', name: 'Uses', labels: ['Mon', 'Tue'], values: [3, 5]}, {type: 'change', name: 'Fix', files: [['a.css', 4, 1]], diff: '+ a'},
  {type: 'pr', name: 'Pull request 1', status: 'draft', checks: [{name: 'Tests', state: 'pass'}]}, {type: 'archive', name: 'e.zip', files: [['a', '1 KB']], total: 1},
  {type: 'link', name: 'Notes', href: 'https://example.com/notes'}, {type: 'file', name: 'x.sketch', size: 4400000}
];

test('there are 16 kinds and every file name maps to one of them, the rest to unknown file', () => {
  assert.equal(UI.result.TYPES.length, 16);
  const want = {'a.md': 'md', 'b.LOG': 'text', 'c.py': 'code', 'd.yaml': 'data', 'e.json': 'data', 'f.csv': 'table', 'g.html': 'page',
    'h.pdf': 'pdf', 'i.svg': 'picture', 'j.mp4': 'video', 'k.mp3': 'audio', 'l.diff': 'change', 'm.zip': 'archive', 'n.bin': 'file', noext: 'file',
    'https://github.com/o/r/pull/12': 'pr', 'https://example.com/x': 'link'};
  for (const [name, kind] of Object.entries(want)) assert.equal(UI.result.kindOf(name), kind, name);
});

test('every kind builds small and big in every state', () => {
  for (const item of ALL) for (const size of ['sm', 'lg']) for (const state of ['ready', 'empty', 'loading', 'error', 'large']) {
    const w = UI.result(item, {size, state});
    assert.equal(w.dataset.type, item.type, item.type);
    assert.equal(w.dataset.size, size);
    assert.equal(w.dataset.state, item.type === 'link' && state === 'large' ? 'ready' : state, item.type + ' ' + state);
  }
});

test('ORCH-2347: a pull request card says the live state word; a conflict says when its checks start', () => {
  const words = item => UI.result(Object.assign({type: 'pr', name: 'Pull request 7'}, item), {size: 'lg'}).textContent;
  const c = words({status: 'conflict'});
  assert.match(c, /Conflict/); assert.match(c, /Checks start after the base branch is merged in/); assert.doesNotMatch(c, /No checks yet|Open/);
  assert.match(words({status: 'conflict', base: 'develop'}), /Checks start after develop is merged in/);
  assert.match(words({status: 'open'}), /Open.*No checks yet/);
  assert.match(words({}), /Open.*No checks yet/, 'no state known yet');
  for (const [status, word] of [['checks failed', 'Checks failed'], ['checks running', 'Checks running'], ['ready to merge', 'Ready to merge'], ['blocked', 'Blocked'], ['behind', 'Behind'], ['merged', 'Merged'], ['closed', 'Closed']]) {
    const w = words({status});
    assert.match(w, new RegExp(word), status); assert.doesNotMatch(w, /No checks yet/, status + ': the word already says where it stands');
  }
  assert.match(words({status: 'draft', checks: [{name: 'Tests', state: 'pass'}, {name: 'Words', state: 'fail'}]}), /Draft.*1 of 2 checks green/);
  assert.match(words({status: '<b>x'}), /Open/, 'a word that is no plain state is not shown');
});

test('the state follows the content: nothing in it is empty, over the limit is too big', () => {
  assert.equal(UI.result({type: 'md', name: 'e.md', text: '  '}).dataset.state, 'empty');
  assert.equal(UI.result({type: 'table', name: 't.csv', text: 'only,a,header'}).dataset.state, 'empty');
  assert.equal(UI.result({type: 'text', name: 'big.log', text: 'x', size: UI.result.LIMIT + 1}).dataset.state, 'large');
  assert.equal(UI.result({type: 'md', name: 'n.md', text: 'hi'}).dataset.state, 'ready');
});

test('markdown hides HTML comments, on one line or over several', () => {
  const w = UI.result({type: 'md', name: 'CLAUDE.local.md', text: '<!-- orch:begin local -->\n# Use orch\nkeep <!-- inline --> this\n<!--\nhidden\n-->\n<!-- orch:end local -->'}, {size: 'lg'});
  const t = w.textContent;
  assert.ok(t.includes('Use orch') && t.includes('keep') && t.includes('this'), t);
  assert.ok(!t.includes('orch:begin') && !t.includes('orch:end') && !t.includes('inline') && !t.includes('hidden') && !t.includes('<!--'), t);
});

test('markdown: an escaped start is plain text and the backslash does not show', () => {
  // the Files page escapes Word paragraphs this way so "# x" is no heading and "- x" no list point
  const w = UI.result({type: 'md', name: 'letter.docx', text: '\\# not a heading\n\n\\- not a point\n\n1\\. not a point\n\n# Real'}, {size: 'lg'});
  const tags = []; (function walk(n) { if (n.tag) tags.push(n.tag); (n.children || []).forEach(walk); })(w.find('result-md')[0]);
  assert.deepEqual(tags.filter(t => /^(h3|h4|ul|li|p)$/.test(t)), ['p', 'p', 'p', 'h3']);
  const t = w.find('result-md')[0].textContent;
  assert.ok(!t.includes('\\'), t);
  assert.ok(t.includes('# not a heading') && t.includes('- not a point') && t.includes('1. not a point') && t.includes('Real'), t);
});

test('loading is busy, an error says it plainly and offers Try again and Download when big', () => {
  const l = UI.result(ALL[0], {state: 'loading'});
  assert.equal(l.find('result-state-box')[0].attrs['aria-busy'], 'true');
  let tried = 0;
  const e = UI.result(Object.assign({download: 'n.md'}, ALL[0]), {size: 'lg', state: 'error', onRetry: () => tried++});
  const box = e.find('result-state-box')[0];
  assert.equal(box.attrs.role, 'alert');
  assert.match(box.textContent, /Can.t preview this file\./);
  assert.match(box.textContent, /Try again/);
  assert.match(box.textContent, /Download/);
  box.all(n => n.tag === 'button')[0].click();
  assert.equal(tried, 1);
});

test('result text is never markup and a web page sits in an empty sandbox', () => {
  markup.length = 0;
  const evil = '<img src=x onerror=alert(1)>';
  for (const item of [{type: 'md', name: evil, text: '# ' + evil + '\n- ' + evil}, {type: 'text', name: 'a', text: evil},
    {type: 'table', name: 'a', text: 'a\n' + evil}, {type: 'data', name: 'a', text: JSON.stringify({k: evil})}])
    for (const size of ['sm', 'lg']) UI.result(item, {size});
  assert.ok(markup.every(m => !m.includes('onerror')), 'item text went into innerHTML');
  const frame = UI.result({type: 'page', name: 'p.html', src: 'p.html'}, {size: 'lg'}).all(n => n.tag === 'iframe')[0];
  assert.equal(frame.attrs.sandbox, '');
  // a page handed over as text (the Files add-on, ORCH-6558) is shown the same way, not called empty
  const own = UI.result({type: 'page', name: 'p.html', size: 20, html: '<h1>Hi</h1>'}, {size: 'sm'}).all(n => n.tag === 'iframe')[0];
  assert.equal(own.srcdoc, '<h1>Hi</h1>'); assert.equal(own.attrs.sandbox, '');
  assert.match(UI.result({type: 'page', name: 'p.html', size: 0, html: ''}, {size: 'sm'}).textContent, /This page is empty/);
});

test('numbers in words use the right singular and plural', () => {
  const one = UI.result({type: 'table', name: 't.csv', text: 'a,b\n1,2'}, {size: 'lg'}).textContent;
  assert.match(one, /1 row · 2 columns/);
  const pdf = UI.result({type: 'pdf', name: 'o.pdf', src: 'o.pdf', pages: 1}).textContent;
  assert.match(pdf, /1 page/);
  assert.doesNotMatch(pdf, /1 pages/);
});

test('a PDF opened big: the viewer on a page of orch, its own tab from a closed frame', () => {
  const big = () => { UI.resultOverlay([{type: 'pdf', name: 'o.pdf', src: 'o.pdf?x', href: 'o.pdf?x'}], 0); return body.lastChild.find('result-ov-body')[0]; };
  assert.equal(big().all(n => n.tag === 'object').length, 1);
  window.origin = 'null';  // what a sandboxed page has
  try {
    const box = big(), link = box.all(n => n.tag === 'a')[0];
    assert.equal(box.all(n => n.tag === 'object').length, 0);  // a white box in every browser
    assert.equal(link.textContent, 'Open in new tab');
    assert.equal(link.href, 'o.pdf?x'); assert.equal(link.target, '_blank');
  } finally { delete window.origin; }
});

test('too big shows only the first part with a plain sentence', () => {
  const rows = 'h\n' + Array.from({length: 20}, (_, i) => 'r' + i).join('\n');
  const w = UI.result({type: 'table', name: 't.csv', text: rows, state: 'large', shown: 3}, {size: 'lg'});
  assert.match(w.textContent, /Too big to show in full/);
  assert.match(w.textContent, /3 of 20 rows/);
});

test('a small widget opens the overlay; the overlay skips links and ← → move through the rest', () => {
  const w = UI.result(ALL[0], {size: 'sm', list: ALL, index: 0});
  const open = w.find('result-open')[0];
  assert.match(open.attrs['aria-label'], /^Open a big preview of n\.md/);
  open.click();
  const d = body.children.at(-1);
  assert.ok(d.open);
  const pos = d.find('result-ov-pos')[0];
  assert.equal(pos.textContent, '1 of 15');
  d.fire('keydown', {key: 'ArrowRight', target: d});
  assert.equal(pos.textContent, '2 of 15');
  d.fire('keydown', {key: 'ArrowLeft', target: d}); d.fire('keydown', {key: 'ArrowLeft', target: d});
  assert.equal(pos.textContent, '15 of 15');
  assert.equal(UI.resultOverlay([ALL[14]], 0), null, 'a plain link has no overlay');
  const link = UI.result(ALL[14]);
  assert.equal(link.tag, 'a');
  assert.equal(link.target, '_blank');
});

test('item links allow only http, https, mailto and relative addresses (javascript:, data:, vbscript: are dropped)', () => {
  const bad = ['javascript:alert(1)', ' JaVaScRiPt:alert(1)', 'java\tscript:alert(1)', 'data:text/html,<b>x</b>', 'vbscript:msgbox(1)', 'blob:http://x/1'];
  const good = ['https://example.com/a', 'http://example.com', 'mailto:a@b.c', 'report.pdf', '/files/a.pdf', '../a.pdf', '//example.com/x'];
  for (const u of bad) assert.equal(UI.result.safeHref(u), '', u);
  for (const u of good) assert.equal(UI.result.safeHref(u), u);
  const hrefs = n => n.all(x => x.tag === 'a' && x.href !== undefined).map(x => x.href);
  for (const u of bad) {
    for (const size of ['sm', 'lg']) {
      assert.deepEqual(hrefs(UI.result({type: 'link', name: 'l', href: u}, {size})), [], u);
      assert.deepEqual(hrefs(UI.result({type: 'file', name: 'f.bin', size: 5, download: u}, {size})), [], u);
    }
    const big = UI.result({type: 'pdf', name: 'o.pdf', size: 20 * 1048576, download: u}, {size: 'lg'});
    assert.deepEqual(hrefs(big), [], u);
    assert.deepEqual(UI.result({type: 'pdf', name: 'o.pdf', src: u}, {size: 'lg'}).all(n => n.data !== undefined), [], u);
  }
  assert.deepEqual(hrefs(UI.result({type: 'link', name: 'l', href: 'https://example.com/'}, {size: 'lg'})), ['https://example.com/']);
});

test('ORCH-5078: a plain link is its name and where it runs, with nothing to click', () => {
  for (const size of ['sm', 'lg']) {
    const n = UI.result({type: 'link', plain: true, name: '127.0.0.1:8765/draft', meta: 'Runs on the workspace\'s computer', href: 'http://127.0.0.1:8765/draft'}, {size});
    assert.equal(n.tag, 'div');
    assert.equal(n.dataset.state, 'ready');
    assert.deepEqual(n.all(x => x.tag === 'a' || x.href !== undefined), []);
    assert.equal(n.textContent, '127.0.0.1:8765/draftRuns on the workspace\'s computer');
  }
});

// ---- ORCH-3275: the Chat's own widgets ----
const leaves = n => [n._text || (n.nodeType === 3 ? n.textContent : ''), ...(n.children || []).flatMap(leaves)].filter(Boolean);
const words = n => leaves(n).join(' ').replace(/\s+/g, ' ').replace(/ :/g, ':').trim();

test('ORCH-3275: a quiet step says what it was in plain words, a known kind with its icon', () => {
  const cases = [
    [{kind: 'push', branch: 'feat/picks', new: true}, 'Pushed commits to feat/picks (a new branch)'],
    [{kind: 'ticket', what: 'made', ticket: 'ORCH-71', title: 'Map of the picks'}, 'Made a new ticket ORCH-71: Map of the picks'],
    [{kind: 'ticket', what: 'moved', ticket: 'ORCH-60', to: 'done'}, 'Moved ORCH-60 to Review'],
    [{kind: 'sent', to: 'Management'}, 'Sent a message to the workspace Management'],
    [{kind: 'secret', ok: true}, 'Secret check: nothing found'],
    [{kind: 'secret', ok: false}, 'The secret check stopped a text'],
    [{kind: 'queued', url: 'https://github.com/o/r/pull/33'}, 'Put pull request 33 in the merge queue'],
    [{kind: 'other'}, ''],
  ];
  for (const [n, want] of cases) assert.equal(UI.noteWords(n), want);
  const a = UI.activity([{words: 'Ran git push', state: 'ok', note: {kind: 'push', branch: 'x'}}], {open: true, cost: 0.4249, model: 'opus'});
  assert.match(words(a), /Pushed commits to x/);
  assert.match(words(a), /This answer cost about \$0\.42 at list price · Opus/);
});

test('ORCH-3275: orch said no names the command, the reason and what the helper did instead', () => {
  const n = UI.saidNo({kind: 'refused', why: 'Merges go through the merge queue here'}, {what: 'gh pr merge 33', next: 'Put pull request 33 in the merge queue'});
  assert.equal(n.dataset.kind, 'refused');
  assert.equal(words(n), 'orch said no to gh pr merge 33: Merges go through the merge queue here What the helper did instead: Put pull request 33 in the merge queue');
  assert.match(words(UI.saidNo({why: 'x'})), /The helper went on without it/);
});

test('ORCH-3275: the plan ticks: done, doing, left out and open, with chips on done steps', () => {
  const p = UI.plan([
    {text: 'Build the page', done: true, chips: [{label: 'Pull request 33', icon: 'pull', href: 'https://github.com/o/r/pull/33'}, {label: 'javascript', href: 'javascript:alert(1)'}]},
    {text: 'First deploy', doing: true}, {text: 'Old idea', wont: true}, {text: 'Look at the live page'},
  ]);
  assert.match(words(p), /2 of 4 done|1 of 4 done/);
  assert.match(words(p), /1 of 4 done/);
  const steps = p.find('chat-plan-step');
  assert.deepEqual(steps.map(s => s.dataset.state), ['done', 'doing', 'wont', 'open']);
  const chips = steps[0].find('chip');
  assert.equal(chips[0].tag, 'a');
  assert.equal(chips[0].href, 'https://github.com/o/r/pull/33');
  assert.equal(chips[1].tag, 'span', 'an unsafe address gives a chip without a link');
});

test('ORCH-3275: one pull request card: failing checks open, the merge line, merged with its time', () => {
  const failed = UI.prCard({url: 'https://github.com/o/r/pull/33', checks: 'Failed', failed: ['Phone layout'], merge: 'Blocked', queued: false});
  assert.equal(failed.dataset.state, 'failed');
  assert.match(words(failed), /Pull request 33.*Checks ✕ Failed ✕ Phone layout.*Merge Blocked/);
  const line = UI.prCard({url: 'https://github.com/o/r/pull/33', checks: 'Running', queued: true, waiting: true});
  assert.match(words(line), /Running.*In the merge queue · merges by itself once the checks pass.*The helper waits for it/);
  const merged = UI.prCard({url: 'https://github.com/o/r/pull/33', checks: 'Passed', merged: true, mergedAt: '10:04', failed: ['old']});
  assert.equal(merged.dataset.state, 'merged');
  assert.equal(words(merged).includes('Checks'), false, 'merged: no checks line, no old failing names');
  assert.match(words(merged), /✓ Merged · 10:04/);
  assert.equal(words(UI.prCard({url: 'https://github.com/o/r/pull/9', checks: 'Passed', failed: ['stale']})).includes('stale'), false,
    'failing names show only while the checks say Failed');
});

test('ORCH-3275: ticket chip, a change of another ticket, the handover as one line', () => {
  const c = UI.ticketChip({key: 'ORCH-60', title: 'Map', status: 'Review', href: '#ticket/t_x'});
  assert.equal(c.tag, 'a'); assert.equal(c.title, 'ORCH-60: Map · Review'); assert.equal(words(c), 'ORCH-60');
  assert.equal(words(UI.ticketChange({what: 'moved', ticket: 'ORCH-60', to: 'review'}, c)), 'Moved ORCH-60 to Review');
  assert.equal(words(UI.ticketChange({what: 'answered', ticket: 'ORCH-61'})), 'Answered a question on ORCH-61');
  assert.match(words(UI.handover({ticket: 'PER-29', open: 2, href: '#ticket/t_y'})), /^Handover written on PER-29 · 2 things still open/);
  assert.match(words(UI.handover({ticket: 'PER-29', open: 0})), /nothing left open/);
});

test('ORCH-3275: a second opinion shows open findings in full, most serious first, and fixed ones as a count', () => {
  const r = UI.secondOpinion({by: 'Codex', findings: [{sev: 'low', text: 'A comment names the wrong folder'}, {sev: 'high', text: 'Deploy runs after a failed build', fixed: true},
    {sev: 'medium', text: 'No lock on the nightly run'}]});
  assert.match(words(r), /Second opinion by Codex · 2 open findings · 1 likely fixed/);
  const open = r.find('chat-review-list')[0].find('chat-review-item').map(words);
  assert.deepEqual(open, ['Medium No lock on the nightly run', 'Low A comment names the wrong folder']);
  assert.match(words(r.find('chat-review-fixed')[0]), /1 finding likely fixed: the helper changed the file it names/);
});

test('ORCH-3275: before and after is a slider; widths are tabs on it', () => {
  const c = UI.compare([{label: 'Computer 1280', before: 'b1.png', after: 'a1.png'}, {label: 'Phone 390', before: 'b2.png', after: 'a2.png'}]);
  const tabs = c.find('chat-compare-tabs')[0].children;
  assert.equal(tabs.length, 2);
  assert.equal(tabs[0].attrs['aria-pressed'], 'true');
  const range = c.all(n => n.tag === 'input')[0];
  range.value = '20'; range.fire('input');
  assert.equal(c.find('chat-compare-pair')[0].style['--cut'], '20%');
  tabs[1].click();
  assert.equal(tabs[1].attrs['aria-pressed'], 'true');
  assert.equal(c.find('chat-compare-before')[0].src, 'b2.png');
  const w = UI.compare([{label: 'Computer 1280', src: 'p1.png'}, {label: 'Phone 390', src: 'p2.png'}]);
  assert.match(words(w), /At 2 widths/);
  assert.equal(w.find('chat-compare-one')[0].src, 'p1.png');
});

test('ORCH-3275: For you card and a stopped service with Start again', () => {
  const f = UI.forYou({title: 'Usage stopped a step', text: 'No room for Reviews.', actions: [{label: 'Open Usage', href: '#addon/usage'}]});
  assert.match(words(f), /For you Usage stopped a step No room for Reviews\. Open Usage/);
  let started = 0;
  const s = UI.service({id: 'web', name: 'Preview', state: 'failing', question: {text: 'It failed 10 times in the last 10 minutes.'}}, {onStart: () => started++, href: '#addon/services'});
  assert.match(words(s), /Preview keeps stopping It failed 10 times/);
  s.all(n => n.tag === 'button')[0].click();
  assert.equal(started, 1);
  assert.match(words(UI.service({id: 'db', state: 'stopped'})), /db stopped/);
});

test('a picture in the strip is read out with the words shown under it (label in name, WCAG 2.5.3)', () => {
  const s = UI.resultStrip([{type: 'picture', name: 'a.png', meta: 'Phone, 390 wide', src: 'a.png'}, {type: 'picture', name: 'b.png', src: 'b.png'}]);
  const [one, two] = s.find('result-thumb');
  assert.equal(one.attrs['aria-label'], 'Phone, 390 wide, open a big preview of a.png');
  assert.equal(two.attrs['aria-label'], 'Open a big preview of b.png');
});

const keyed = (box, k) => box.all(n => n.dataset?.key === 'chat-result-' + k)[0];
test('the review card in the chat (ORCH-7008): picture, three lines of what you got, Later and Done on it', () => {
  const did = [], c = UI.chatResult({id: 't_1', title: 'Trip page', got: ['One', 'Two', 'Three', 'Four', 'Five'].map(text => ({text})), shots: [{label: 'The page', src: '/p.png', type: 'img'}, {label: 'Phone', src: '/q.png', type: 'img'}],
    open: '#review?card=x', onLater: () => did.push('later'), onDone: () => did.push('done')});
  const said = words(c);
  assert.match(said, /Three/); assert.doesNotMatch(said, /Four/); assert.match(said, /and 2 more/);
  const by = k => keyed(c, k + '-t_1');
  by('later').click(); by('done').click();
  assert.deepEqual(did, ['later', 'done']);
  assert.equal(by('pic').getAttribute('aria-label'), 'Open The page large (1 more)');
  assert.equal(c.find('primary').length, 0, 'the chat keeps its one filled button for the question');
});
test('the review card in the chat: an open question takes Done away and says why; put off it is one line with Show', () => {
  const held = UI.chatResult({id: 'a', title: 'Trip page', blocked: 'A question on this ticket still waits for your answer.', onDone: () => {}, onLater: () => {}});
  assert.ok(!keyed(held, 'done-a')); assert.match(words(held), /still waits for your answer/);
  const later = UI.chatResult({id: 'a', title: 'Trip page', state: 'later', onShow: () => {}, onDone: () => {}});
  assert.match(words(later), /It still waits for you/);
  assert.ok(keyed(later, 'show-a') && !keyed(later, 'done-a'));
});

const asked = o => { const c = UI.chatCard({id: 'q', title: 'Which ferry?', label: 'Question', ...o}); return {c, by: k => c.all(n => n.dataset?.key === 'asked-card-' + k + '-q')[0], said: words(c)}; };
test('ORCH-7038: a card you decide on is its answers: the suggested one filled, only on the newest card', () => {
  const got = [], o = {answers: [{id: 'n', label: 'Night', suggested: true}, {id: 'd', label: 'Day'}], facts: ['One', 'Two', 'Three'], onAnswer: a => got.push(a), onWrite: t => got.push(t)};
  const one = asked(o);
  one.by('option-1').click(); assert.deepEqual(got, ['d']);
  assert.match(one.said, /1 more/); assert.doesNotMatch(one.said, /Three/);
  assert.equal(one.c.find('primary').length, 1); assert.equal(asked({...o, quiet: true}).c.find('primary').length, 0);
  const line = one.c.find('live-ask-line')[0]; assert.equal(line.hidden, true, 'the buttons come first'); one.by('write').click(); assert.equal(line.hidden, false);
  assert.equal(asked({onWrite() {}}).c.find('live-ask-line')[0].hidden, false, 'a question without answers is written');
});
test('ORCH-7038: many of something: three ideas, three pictures, two changes, four rows, and the way to the rest', () => {
  const many = n => Array.from({length: n}, (_, i) => 'Thing ' + (i + 1) + '.');
  const ideas = asked({ideas: many(12), onSorting() {}}); assert.match(ideas.said, /Thing 3\./); assert.doesNotMatch(ideas.said, /Thing 4\./); assert.ok(ideas.by('sort') && !ideas.by('save'));
  const sorting = asked({ideas: many(12), sorting: true, sorted: {1: 'Keep'}, onSort() {}, onSave() {}}); assert.equal(sorting.c.find('segmented').length, 12); assert.match(words(sorting.by('save')), /Save, 11 left for later/);
  assert.equal(asked({ideas: many(2), sorted: {}, onSave() {}}).by('save').disabled, true);
  const pics = asked({family: 'look', shots: many(30).map(label => ({label, src: '/x'}))}); assert.equal(pics.c.find('asked-card-pic').length, 3); assert.match(pics.said, /\+27/);
  const ch = asked({changes: many(5).map(to => ({from: 'a', to}))}); assert.doesNotMatch(ch.said, /Thing 3\./); ch.by('changes').click(); assert.match(words(ch.c), /Thing 5\./);
  const joint = asked({rows: many(6).map(name => ({name}))}); assert.doesNotMatch(joint.said, /Thing 5\./); joint.by('rows').click(); assert.match(words(joint.c), /Thing 6\./, 'one answer goes to all, so all can be read');
});
test('ORCH-7038: a look ends with Later and its word; folded it is one line with one way back', () => {
  const look = asked({family: 'look', okWord: 'Looks good', onOk() {}, onLater() {}}); assert.ok(look.by('done') && look.by('later')); assert.equal(look.c.find('asked-card-dot').length + look.c.find('primary').length, 0);
  const done = asked({state: 'done', did: 'You answered: Day', again: {label: 'Change', onClick() {}}, answers: [{id: 'd', label: 'Day'}]});
  assert.match(done.said, /You answered: Day/); assert.ok(done.by('again') && !done.by('option-0'));
  assert.ok(!asked({state: 'saving', did: 'x', again: {label: 'Change', onClick() {}}}).by('again'), 'not while Undo still works');
  assert.ok(asked({state: 'line', onShow() {}}).by('show') && asked({state: 'later', onShow() {}}).by('show'));
  const r = UI.chatResult({id: 'a', title: 'Trip', state: 'done', onAgain() {}}); assert.ok(keyed(r, 'again-a'));
});
const acts = o => { const c = UI.chatAct({id: 'q', title: 'Put it online?', label: 'Put it live', family: 'only', ...o}); return {c, by: k => c.all(n => n.dataset?.key === 'asked-card-' + k + '-q')[0], said: words(c)}; };
test('ORCH-7039: a real act shows its step only after the first button; while it goes nothing can be pressed', () => {
  const got = [], o = {act: {label: 'Put it live'}, step: 'This is the real step.', now: 'Put it live now', onArm: () => got.push('arm'), onDisarm: () => got.push('back'), onNow: () => got.push('now'), onNo() {}, onLater() {}};
  const one = acts(o); assert.ok(!one.by('now')); one.by('act').click();
  const two = acts({...o, armed: true}); assert.match(two.said, /real step/); assert.equal(two.by('act').disabled, true); two.by('not-yet').click(); two.by('now').click();
  assert.deepEqual(got, ['arm', 'back', 'now']);
  const busy = acts({...o, armed: true, busy: 'Putting it live'}); assert.ok(!busy.by('now')); assert.ok(['act', 'later', 'no'].every(k => busy.by(k).disabled));
});
test('ORCH-7039: Undo on an answered line has its own step; without an act there is none', () => {
  const o = {state: 'done', did: 'You ran it', onArm() {}, onNow() {}, step: 'It goes off again.', now: 'Undo now'};
  assert.ok(!acts(o).by('act')); assert.ok(acts({...o, act: {label: 'Undo'}}).by('act') && !acts({...o, act: {label: 'Undo'}}).by('now'));
  assert.ok(acts({...o, act: {label: 'Undo'}, armed: true}).by('now'));
});
test('ORCH-7039: no act, way on or step is a filled button, so the card adds none to the page or the Focus panel', () => {
  const act = {act: {label: 'Put it live'}, step: 'Real.', now: 'Put it live now', onNo() {}, onLater() {}};
  const ways = {family: 'needs', kind: 'blocked', ways: [{label: 'Remind', suggested: true}, {label: 'Start fresh'}], onSay() {}}, tries = {family: 'needs', kind: 'try', steps: ['One'], asking: true, onOk() {}, onNo() {}, onWrite() {}};
  for (const o of [act, {...act, armed: true}, {...act, state: 'done', armed: true}, ways, tries]) assert.equal(acts(o).c.find('primary').length, 0);
});
test('ORCH-7039: steps to try are ticked; what went wrong is written only after It does not work', () => {
  const o = {family: 'needs', kind: 'try', steps: ['One', 'Two'], ticked: new Set([1]), onOk() {}, onNo() {}, onWrite() {}};
  const t = acts(o); assert.equal(t.by('tick-1').checked, true); assert.equal(t.by('tick-0').checked, false); assert.ok(!t.by('text')); assert.ok(acts({...o, asking: true}).by('text'));
});
