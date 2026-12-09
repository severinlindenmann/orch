'use strict';
// ORCH-3495 / ORCH-3528: the left menu has no scroll bar, so when it goes on below its edge UI.moreBelow (kit,
// workspace/src/orch_ui/static/components.js) shows one row after the list. The More (n) toggle is no place and is not
// counted, but when only it is cut off the row must still say so ('More below · More (1)'), at every height.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const KIT = fs.readFileSync(path.join(__dirname, '../../../workspace/src/orch_ui/static/components.js'), 'utf8');
const ROW = 34;
const rect = (top, height) => ({top, bottom:top + height, left:0, right:192, width:192, height});

function node(tag, props = {}) {
  const attrs = {}, kids = [];
  const n = {tagName:tag.toUpperCase(), attrs, children:kids, hidden:false, style:{}, title:'', textContent:'',
    nextElementSibling:null, parent:null,
    classList:{contains:c => (attrs.class || '').split(' ').includes(c)},
    set className(v) { attrs.class = v; }, get className() { return attrs.class || ''; },
    setAttribute(k, v) { attrs[k] = String(v); }, getAttribute(k) { return k in attrs ? attrs[k] : null; },
    hasAttribute(k) { return k in attrs; },
    append(...c) { for (const x of c) { x.parent = n; kids.push(x); } },
    after(x) { n.nextElementSibling = x; },
    addEventListener() {}, getClientRects:() => [1], getBoundingClientRect:() => rect(0, 0),
    querySelector:s => (s === '.nav-label' ? kids.find(k => k.classList.contains('nav-label')) || null : null),
    querySelectorAll:() => [], ...props};
  return n;
}

// The menu: rows of ROW px from the top of a list `height` px high; `more` adds the More (n) toggle as the last row.
function menu(labels, height, {more = null, open = false, scrollTop = 0} = {}) {
  const rows = labels.map(l => ({label:l, fold:false}));
  if (more) rows.push({label:more, fold:true});
  const items = rows.map((r, i) => {
    const it = node(r.fold ? 'button' : 'a', {getBoundingClientRect:() => rect(i * ROW - list.scrollTop, ROW)});
    it.className = 'nav-item' + (r.fold ? ' nav-more' : '');
    if (r.fold) it.setAttribute('aria-expanded', String(open));
    const lab = node('span'); lab.className = 'nav-label'; lab.textContent = r.label; it.append(lab);
    return it;
  });
  const list = node('div', {scrollHeight:rows.length * ROW, clientHeight:height, scrollTop,
    getBoundingClientRect:() => rect(0, height),
    querySelectorAll:s => (s === ':is(a,button).nav-item' ? items : [])});
  list.className = 'sidebar-scroll';
  const document = {body:node('body'), documentElement:{clientHeight:800}, addEventListener() {},
    createElement:node, querySelector:() => null, querySelectorAll:() => []};
  const c = {window:{}, document, navigator:{}, setTimeout, clearTimeout, innerHeight:800,
    addEventListener() {}, requestAnimationFrame:() => 0, matchMedia:() => ({matches:false})};
  vm.createContext(c); vm.runInContext(KIT, c);
  const btn = c.window.UI.moreBelow(list);
  return {hidden:btn.hidden, text:btn.hidden ? '' : (btn.children[1].textContent + ' ' + btn.children[2].textContent).trim(),
    title:btn.title};
}

const ADDONS = ['Automation', 'Factory', 'Live', 'Usage'];

test('only the More (1) row is cut off: the row says More below and names it (ORCH-3528, 900x560)', () => {
  // the More row shows 5 px: everything above fits
  const r = menu(ADDONS, ADDONS.length * ROW + 5, {more:'More (1)'});
  assert.equal(r.hidden, false);
  assert.equal(r.text, 'More below · More (1)');
  assert.equal(r.title, 'More below: More (1)');
});

test('at every height the cut-off More row is never silent', () => {
  for (let h = ROW; h < (ADDONS.length + 1) * ROW - 4; h++) {
    const r = menu(ADDONS, h, {more:'More (1)'});
    assert.equal(r.hidden, false, 'hint at height ' + h);
    assert.match(r.title, /More \(1\)$/, 'names More (1) at height ' + h);
  }
});

test('places below are counted, the More row is named after them but not counted', () => {
  const r = menu(ADDONS, 3 * ROW, {more:'More (2)'});
  assert.equal(r.text, '1 more below · Usage', 'the +k counts places only');
  assert.equal(r.title, '1 more below: Usage, More (2)');
  assert.equal(menu(ADDONS, 2 * ROW, {more:'More (2)'}).text, '2 more below · Live +1');
});

test('an open fold (Fewer) hides nothing and is not named', () => {
  assert.equal(menu(ADDONS, ADDONS.length * ROW + 5, {more:'Fewer', open:true}).hidden, true);
  const r = menu(ADDONS, 3 * ROW, {more:'Fewer', open:true});
  assert.equal(r.title, '1 more below: Usage');
});

test('nothing below the edge, or scrolled to the end: no row', () => {
  assert.equal(menu(ADDONS, (ADDONS.length + 1) * ROW, {more:'More (1)'}).hidden, true);
  const h = 3 * ROW;
  assert.equal(menu(ADDONS, h, {more:'More (1)', scrollTop:(ADDONS.length + 1) * ROW - h}).hidden, true);
  assert.equal(menu(ADDONS, ADDONS.length * ROW).hidden, true, 'no More row at all');
});
