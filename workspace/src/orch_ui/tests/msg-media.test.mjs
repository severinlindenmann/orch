import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import {readFileSync} from 'node:fs';

// ORCH-3603 (owner picked draft A on ORCH-3413): UI.msgMedia puts pictures in the chat bubble (one, two side by side,
// a grid from three on, nine shown), other files as one row with name and size; names only ever by textContent.
const read = f => readFileSync(new URL('../static/' + f, import.meta.url), 'utf8');

class N {
  constructor(tag) { this.tag = tag; this.children = []; this.attrs = {}; this.dataset = {}; this.style = {}; this.className = ''; this.own = ''; this.hidden = false; this.innerHTMLSets = 0; }
  set textContent(v) { this.own = String(v); this.children = []; }
  get textContent() { return this.own + this.children.map(c => c.textContent).join(''); }
  set innerHTML(v) { this.innerHTMLSets++; this.own = ''; }
  append(...c) { c.forEach(x => { this.children.push(x); x.parentNode = this; }); }
  setAttribute(k, v) { this.attrs[k] = v; }
  getAttribute(k) { return k === 'src' ? this.src : this.attrs[k]; }
  all(pred, out = []) { if (pred(this)) out.push(this); this.children.forEach(c => c.all(pred, out)); return out; }
  byClass(c) { return this.all(n => n.className.split(' ').includes(c)); }
  querySelectorAll(sel) { return this.byClass(sel.replace(/^\./, '')); }
  querySelector(sel) { return this.all(n => n.tag === sel)[0] || null; }
}
function load() {
  const opened = [];
  const document = {createElement: t => new N(t)};
  const UI = {reviewViewer: (shots, i, o) => { opened.push({shots, i, o}); return {}; }};
  vm.runInNewContext(read('widgets.js'), {window: {UI, icon: () => '<svg></svg>'}, document, setTimeout, clearTimeout, console});
  return {UI, opened};
}
const pic = n => ({name: 'p' + n + '.jpg', src: '/f/p' + n + '.jpg', picture: true});

test('one, two and three or more pictures: own shape, side by side, then a grid', () => {
  const {UI} = load();
  const one = UI.msgMedia([pic(1)]).byClass('msg-pics')[0];
  assert.equal(one.dataset.count, '1');
  assert.ok(!one.className.includes('grid'));
  assert.equal(UI.msgMedia([pic(1), pic(2)]).byClass('msg-pics')[0].dataset.count, '2');
  const grid = UI.msgMedia([pic(1), pic(2), pic(3)]).byClass('msg-pics')[0];
  assert.match(grid.className, /\bgrid\b/);
});

test('past nine the ninth tile says how many more; the rest stay in the viewer\'s row', () => {
  const {UI} = load();
  const box = UI.msgMedia(Array.from({length: 12}, (_, i) => pic(i + 1)));
  const tiles = box.byClass('msg-pic');
  assert.equal(tiles.length, 12);
  assert.deepEqual(tiles.map(t => t.hidden), [...Array(9).fill(false), true, true, true]);
  assert.equal(box.byClass('msg-pic-more')[0].textContent, '+3');
  assert.match(tiles[8].attrs['aria-label'], /3 more pictures/);
});

test('a click opens every picture of the message large at the one clicked, with Previous and Next', () => {
  const {UI, opened} = load();
  const box = UI.msgMedia([pic(1), pic(2), {name: 'plan.pdf', size: 98304}]);
  box.byClass('msg-pic')[1].onclick();
  assert.equal(opened.length, 1);
  assert.equal(opened[0].i, 1);
  assert.equal(opened[0].shots.map(s => s.label).join(), 'p1.jpg,p2.jpg');
  assert.equal(opened[0].shots[1].src, '/f/p2.jpg');
});

test('in a page that opens pictures itself (scope) the tiles carry no click of their own', () => {
  const {UI} = load();
  const box = UI.msgMedia([pic(1)], {scope: true});
  assert.equal(box.byClass('msg-pic')[0].onclick, undefined);
});

test('other files are one row with name and size; the name is text only', () => {
  const {UI} = load();
  const box = UI.msgMedia([{name: '<img src=x onerror=alert(1)>.pdf', size: 98304, href: '/f/plan.pdf'}, {name: 'notes.txt', size: '2 KB'}]);
  const rows = box.byClass('msg-file');
  assert.equal(rows.length, 2);
  assert.equal(rows[0].tag, 'a');
  assert.equal(rows[0].href, '/f/plan.pdf');
  assert.match(rows[0].textContent, /^<img src=x onerror=alert\(1\)>\.pdf96 KB$/);
  assert.equal(rows[1].tag, 'span', 'no address: a plain row');
  assert.equal(box.byClass('msg-pics').length, 0);
  assert.equal(UI.sizeWords(1887436), '1.8 MB');
  assert.equal(UI.msgMedia([]), null);
});
