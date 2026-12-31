'use strict';
// ORCH-3484 (owner picked draft C): lists with a row menu, fold and sort, and the view's search over every list.
const test = require('node:test');
const assert = require('node:assert/strict');

class El {
  constructor(tag) { this.tagName = tag.toUpperCase(); this.className = ''; this.dataset = {}; this.attrs = {}; this.kids = []; this.text = ''; this.style = {}; this.parent = null; this.value = ''; this._on = {}; }
  get classList() { const self = this; return {add: c => { self.className = (self.className + ' ' + c).trim(); }, contains: c => self.className.split(' ').includes(c)}; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k] ?? null; }
  set textContent(v) { this.text = String(v); this.kids = []; }
  get textContent() { return this.text + this.kids.map(k => k.textContent).join(''); }
  set type(v) { this.attrs.type = v; } set placeholder(v) { this.attrs.placeholder = v; } set title(v) { this.attrs.title = v; }
  append(...c) { for (const x of c) { if (x && x.tagName === '#FRAG') { this.append(...x.kids); continue; } const n = typeof x === 'string' ? Object.assign(new El('#text'), {text: x}) : x; n.parent = this; this.kids.push(n); } }
  prepend(...c) { const old = this.kids; this.kids = []; this.append(...c); this.kids.push(...old); }
  replaceChildren(...c) { this.kids = []; this.append(...c); }
  addEventListener(ev, fn) { (this._on[ev] = this._on[ev] || []).push(fn); }
  focus() { global.focused = this; }
  remove() { if (this.parent) this.parent.kids = this.parent.kids.filter(k => k !== this); }
  get childNodes() { return this.kids; }
  all() { return this.kids.flatMap(k => [k, ...k.all()]); }
  cls(c) { return this.all().filter(n => n.className.split(' ').includes(c)); }
  querySelectorAll() { return this.all(); }
}
global.document = {createElement: t => new El(t), createElementNS: (_, t) => new El(t), createDocumentFragment: () => new El('#frag')};
global.location = {hash: '#addon/publish'};
global.window = {innerWidth: 1440, UI: {pageRoom: Object.assign(() => 1440, {under: () => false})}};
const B = require('../src/orch_dashboard/web/blocks.js');

const words = n => n.textContent;
const file = (i, extra = {}) => ({
  title: `file-${i}.pdf`, subtitle: `“Note ${i}”`, meta: ['Kept'], tag: 'file', icon: 'file',
  when: {at: `2026-12-0${1 + (i % 8)}T10:00:00Z`, ends: i % 2 ? `2026-12-${10 + i}T10:00:00Z` : null},
  detail: [{label: 'Note', value: `Note ${i}`}, {label: 'End', value: 'Kept until you delete it'}],
  actions: [
    {label: 'Copy link', action: {op: 'link.copy', args: {id: `f_${i}abc`}}},
    {label: 'Extend', action: {op: 'link.extend', args: {id: `f_${i}abc`}}},
    {label: 'Pin', action: {op: 'link.pin', args: {id: `f_${i}abc`}}},
    {label: 'Stop sharing', tone: 'bad', action: {op: 'link.stop', args: {id: `f_${i}abc`}}},
  ], ...extra,
});
const app = (name, pinned) => ({
  title: name, subtitle: 'Running · Python app', meta: ['Kept'], tag: 'app', icon: 'globe',
  actions: [
    {label: 'Open', action: {op: 'app.open', args: {name}}},
    {label: 'Copy link', action: {op: 'app.copy', args: {name}}},
    {label: pinned ? 'Unpin' : 'Pin', action: {op: pinned ? 'app.unpin' : 'app.pin', args: {name}}},
  ],
});
const FIND = {placeholder: 'Find by name, note or ticket', filters: [{label: 'Files', tag: 'file'}, {label: 'Apps', tag: 'app'}]};
const list = (title, items, extra = {}) => ({type: 'list', title, compact: true, menu: true, items, ...extra});
const view = () => [
  list('Pinned', [app('travel-budget', true)], {count: 1}),
  list('Ending soon', Array.from({length: 10}, (_, i) => file(i)), {count: 10, fold: 6, meta: 'in the next 3 days'}),
  list('Everything else', Array.from({length: 50}, (_, i) => file(100 + i)), {count: 55, fold: 0, sort: true}),
  list('Everything else', [...Array.from({length: 4}, (_, i) => file(200 + i)), app('zebra-app')]),
  {type: 'footnote', text: 'Stop sharing to close the link.'},
];
const draw = (blocks = view()) => { const host = new El('div'); host.append(B.render(blocks, {links: true, find: FIND})); return host; };
const sections = host => host.cls('blk-menu');
const title = s => s.cls('blk-title')[0].textContent;
const rows = s => s.cls('mrow');
const click = n => { assert.ok(n && n.onclick, 'clickable'); n.onclick({target: n}); };

test('a menu row: pin button, one visible action, the rest behind "…"', () => {
  const pinned = rows(sections(draw())[0])[0];
  const pin = pinned.cls('mrow-pin')[0];
  assert.equal(pin.dataset.native, 'app-unpin');
  assert.equal(pin.attrs['aria-pressed'], 'true');
  assert.equal(pin.attrs['aria-label'], 'Pin travel-budget', 'one name; aria-pressed carries the state');
  const visible = pinned.cls('mrow-acts')[0].kids.filter(k => k.tagName === 'BUTTON');
  assert.deepEqual(visible.map(b => b.dataset.native || b.className.includes('mrow-more') && 'more'), ['app-open', 'more']);
  const f = rows(sections(draw())[1])[0];
  assert.deepEqual(f.cls('mrow-main').map(b => [b.dataset.native, words(b)]), [['link-open', 'Open']], 'a file row opens its link, Copy link is in the menu');
  assert.equal(f.cls('mrow-pin')[0].dataset.native, 'link-pin');
  assert.equal(f.cls('mrow-pin')[0].dataset.linkId, 'f_0abc');
  assert.ok(!f.all().some(n => n.dataset.native === 'link-stop'), 'Stop sharing is never on the row');
});

test('a group folds after N rows and opens in place; the pages of one title are one list', () => {
  const host = draw();
  const [pins, soon, rest] = sections(host);
  assert.equal(sections(host).length, 3, 'two "Everything else" blocks are one list');
  assert.equal(rows(pins).length, 1);
  assert.equal(rows(soon).length, 6);
  const fold = soon.cls('blk-fold')[0];
  assert.equal(words(fold), 'Show all 10');
  assert.equal(rows(rest).length, 0, 'fold 0: the heading only');
  assert.equal(words(rest.cls('blk-count')[0]), '55');
  click(rest.cls('blk-fold')[0]);
  const opened = sections(host)[2];
  assert.equal(rows(opened).length, 55, 'every page joined');
  assert.equal(words(opened.cls('blk-fold')[0]), 'Show less');
  assert.equal(opened.cls('blk-fold')[0].attrs['aria-expanded'], 'true');
});

test('the sort of an opened list: Name, then Ends soonest with no end last', () => {
  const host = draw();
  const sel = sections(host)[2].cls('blk-sort')[0];
  assert.ok(sel, 'the open list has its sort');
  sel.value = 'name'; sel.onchange();
  const names = rows(sections(host)[2]).map(r => words(r.cls('mrow-title')[0]));
  assert.deepEqual(names, [...names].sort((a, b) => a.localeCompare(b)));
  const s2 = sections(host)[2].cls('blk-sort')[0]; s2.value = 'ends'; s2.onchange();
  const last = rows(sections(host)[2]).map(r => words(r.cls('mrow-title')[0])).pop();
  assert.equal(last, 'zebra-app', 'no end date sorts last');
  sections(host)[2].cls('blk-sort')[0].value = 'new'; sections(host)[2].cls('blk-sort')[0].onchange();
  click(sections(host)[2].cls('blk-fold')[0]);   // closed again for the next test
});

test('search: one Found list over every group and page, filters by tag, and an empty answer offers Clear search', () => {
  const host = draw();
  const input = host.cls('find-box')[0].kids.find(k => k.tagName === 'INPUT');
  input.value = 'file-20'; input.oninput();
  const found = sections(host);
  assert.equal(found.length, 1);
  assert.equal(title(found[0]), 'Found');
  assert.deepEqual(rows(found[0]).map(r => words(r.cls('mrow-title')[0])), ['file-200.pdf', 'file-201.pdf', 'file-202.pdf', 'file-203.pdf'], 'a match on the second page is found');
  assert.ok(host.all().some(n => n.className === 'blk-footnote' || words(n) === 'Stop sharing to close the link.'), 'the footnote stays');
  input.value = 'app'; input.oninput();
  const seg = host.cls('segmented')[0].kids;
  assert.deepEqual(seg.map(b => words(b)), ['All2', 'Files0', 'Apps2']);
  click(seg[2]);
  assert.deepEqual(rows(sections(host)[0]).map(r => words(r.cls('mrow-title')[0])), ['travel-budget', 'zebra-app'], 'pinned first');
  input.value = 'nothing like this'; input.oninput();
  assert.ok(host.all().some(n => words(n).startsWith('Nothing found for')));
  const clear = host.all().find(n => n.tagName === 'BUTTON' && words(n) === 'Clear search');
  click(clear);
  click(host.cls('segmented')[0].kids[0]);
  assert.equal(sections(host).length, 3, 'back to the groups');
});

test('a filter without a search keeps only its rows and hides an empty group', () => {
  const host = draw();
  click(host.cls('segmented')[0].kids[1]);   // Files
  assert.deepEqual(sections(host).map(title), ['Ending soon', 'Everything else']);
  assert.equal(words(sections(host)[1].cls('blk-count')[0]), '54');
  click(host.cls('segmented')[0].kids[0]);
});

test('after a refresh merged into the page, Files / Apps and search still change the list on screen (ORCH-4019)', () => {
  const live = draw();                          // what the person sees
  const shown = live.cls('blk-menus')[0];
  const fresh = draw();                         // the refresh: the page copies its attributes onto the shown nodes only
  fresh.cls('blk-menus')[0].isConnected = false;
  global.document.querySelector = sel => (sel === '[data-menus]' ? shown : null);
  global.document.querySelectorAll = sel => (sel === '[data-menus]' ? [shown] : []);
  try {
    const seg = live.cls('segmented')[0].kids;
    click(seg[2]);                              // Apps, its click handler from the first draw
    assert.deepEqual(sections(live).map(title), ['Pinned', 'Everything else'], 'only groups with apps are on screen');
    assert.deepEqual(sections(live).map(s => words(s.cls('blk-count')[0])), ['1', '1'], 'one app in each');
    assert.equal(seg[2].attrs['aria-pressed'], 'true');
    assert.equal(seg[0].attrs['aria-pressed'], 'false');
    const input = live.cls('find-box')[0].kids.find(k => k.tagName === 'INPUT');
    input.value = 'zebra'; input.oninput();
    assert.equal(title(sections(live)[0]), 'Found');
    assert.equal(words(seg[2].kids[1]), '1', 'the count on screen follows the search');
    input.value = ''; input.oninput();
    click(seg[0]);
    assert.equal(sections(live).length, 3, 'All brings every group back');
  } finally {
    delete global.document.querySelector; delete global.document.querySelectorAll;
  }
});

test('a view without find, menu or fold is drawn as before', () => {
  const host = new El('div');
  host.append(B.render([{type: 'list', title: 'Plain', items: [{title: 'a'}]}], {}));
  assert.equal(host.cls('blk-menus').length, 0);
  assert.equal(host.cls('find-bar').length, 0);
});

test('kit icons get the svg namespace before they are parsed (else they draw nothing)', () => {
  let parsed = '';
  global.window.icon = () => '<svg class="ic" viewBox="0 0 24 24"><path d="M0 0"/></svg>';
  global.DOMParser = class { parseFromString(s) { parsed = s; return {documentElement: Object.assign(new El('svg'), {localName: 'svg'})}; } };
  global.document.importNode = n => n;
  draw();
  assert.match(parsed, /^<svg xmlns="http:\/\/www\.w3\.org\/2000\/svg"/);
  delete global.window.icon;
});

test('typing keeps the same search box (no lost space, letters or focus) and matches every word', () => {
  const host = draw();
  const box = () => host.cls('find-box')[0].kids.find(k => k.tagName === 'INPUT');
  const input = box();
  input.value = 'file-20 '; input.oninput();
  assert.equal(box(), input, 'the box is not built again while typing');
  assert.equal(input.value, 'file-20 ', 'the space stays');
  input.value = 'file-20 note 201'; input.oninput();
  assert.deepEqual(rows(sections(host)[0]).map(r => words(r.cls('mrow-title')[0])), ['file-201.pdf']);
  input.value = ''; input.oninput();
});

test('a pin click shows the new state at once, before the page refreshes (ORCH-3530)', () => {
  const pin = rows(sections(draw())[0])[0].cls('mrow-pin')[0];
  assert.equal(pin.attrs['aria-pressed'], 'true');
  for (const fn of pin._on.click) fn({});
  assert.equal(pin.attrs['aria-pressed'], 'false');
  assert.equal(pin.attrs.title, 'Pin');
  for (const fn of pin._on.click) fn({});
  assert.equal(pin.attrs['aria-pressed'], 'true');
  assert.equal(pin.attrs.title, 'Unpin');
});

test('a chip in the quiet line shortens with an ellipsis instead of being cut off (ORCH-3530)', () => {
  const css = require('node:fs').readFileSync(require.resolve('../../../workspace/src/orch_ui/static/widgets.css'), 'utf8');
  assert.match(css, /\.mrow-sub \.chip\{[^}]*text-overflow:ellipsis/);
});

test('on the phone a switch and its word go under the text as one pair, with room to the edge (ORCH-6542)', () => {
  const css = require('node:fs').readFileSync(require.resolve('../../../workspace/src/orch_ui/static/widgets.css'), 'utf8');
  const phone = css.split('\n').find(l => l.startsWith('@media(max-width:600px)') && l.includes('.acc-li>.switch-text')) || '';
  assert.match(phone, /\.li-row:has\(~\.switch-text\)\{flex:1 1 100%/);
  assert.match(phone, /\.switch-text\{margin:0 0 var\(--s3\) auto\}/);
  assert.match(phone, /~\.switch\{margin:0 var\(--s4\) var\(--s3\) 0\}/);
});

test('after a refresh that puts a new row on top, "…" opens the menu of the row it stands in, with its state now (ORCH-5476)', () => {
  // the page merges a redraw into the rows it shows (app.js sync): the old nodes stay, with their handlers, and get
  // the new texts and attributes
  const merge = (live, fresh) => {
    live.className = fresh.className; live.text = fresh.text; live.attrs = {...fresh.attrs}; live.dataset = {...fresh.dataset};
    fresh.kids.forEach((k, i) => { if (live.kids[i]) merge(live.kids[i], k); else live.append(k); });
  };
  const draw = items => B.render([{type: 'list', title: 'This week', menu: true, count: items.length, items}], {links: true});
  const body = document.body, seen = [];
  document.body = {append: d => { d.querySelector = () => null; seen.push(d); }};
  try {
    const page = draw([app('poll'), app('board')]);
    merge(page, draw([app('new-page'), {...app('poll'), detail: [{label: 'State', value: 'Stopped'}]}, app('board')]));
    const more = page.cls('mrow-more');
    assert.deepEqual(more.map(b => b.attrs['aria-label']), ['More for new-page', 'More for poll', 'More for board']);
    more.forEach(b => b.onclick());
    assert.deepEqual(seen.map(d => d.attrs['aria-label']), ['new-page', 'poll', 'board']);
    assert.match(seen[1].textContent, /StateStopped/);
  } finally { document.body = body; }
});

test('each list says which one it is, so a refresh without the list above it keeps the fold and sort buttons on their own list (ORCH-5074)', () => {
  // the page merges a redraw by data-key (app.js nodeKey): without one, lists are matched by their place
  const keys = lists => draw(lists).cls('blk-menu').map(s => s.dataset.key);
  assert.deepEqual(keys([list('Pinned', [file(1)]), list('Shared', [file(2)])]), ['mlist:Pinned', 'mlist:Shared']);
  assert.deepEqual(keys([list('Shared', [file(2)])]), ['mlist:Shared']);
});

// ORCH-6741: on a phone the tag "Anyone with the link" left no room, and an app's Running / Stopped was cut away
test('at phone width a row with a tag wraps its quiet line instead of cutting it', () => {
  const css = require('node:fs').readFileSync(require('node:path').join(__dirname, '../../../workspace/src/orch_ui/static/widgets.css'), 'utf8');
  assert.match(css, /\.mrow-line:has\(\.mrow-sub \.chip\)\{flex-wrap:wrap\}/);
  assert.match(css, /\.mrow-line>\.mrow-sub:has\(\.chip\)\{flex-basis:100%;white-space:normal/);
});
