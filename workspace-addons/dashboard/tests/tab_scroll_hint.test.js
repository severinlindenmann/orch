'use strict';
// ORCH-3742: a tab row cut at a screen edge (Settings, Skills, a ticket on a phone) says so. The kit's components.js
// marks it [data-more] / [data-more-end] / [data-more-start]; components.css draws a fade and a chevron at the cut end.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const STATIC = path.join(__dirname, '../../../workspace/src/orch_ui/static');
const KIT = fs.readFileSync(path.join(STATIC, 'components.js'), 'utf8');
const CSS = fs.readFileSync(path.join(STATIC, 'components.css'), 'utf8');

// A row 300 px wide at x 0 holding tabs of the given widths (gap 0); scrollLeft (kept in range, as a browser does)
// moves the tabs' rects.
function world(widths, {selected = 0, overflow = 'auto', clientWidth = 300} = {}) {
  const listeners = {};
  let left = 0;
  const row = {dataset:{}, clientWidth, get scrollLeft() { return left; }, set scrollLeft(v) { left = Math.max(0, Math.min(this.scrollWidth - clientWidth, v)); }, classList:{contains:c => c === 'tabs'},
    get scrollWidth() { return Math.max(clientWidth, widths.reduce((a, b) => a + b, 0)); },
    getBoundingClientRect:() => ({left:0, right:clientWidth, width:clientWidth, top:0, bottom:44, height:44}),
    scrollBy({left:by}) { this.scrollLeft += by; }};
  let x = 0;
  const tabs = widths.map((w, i) => { const at = x; x += w; const t = {i, text:'Tab ' + i, getAttribute:k => (k === 'aria-selected' ? String(i === selected) : null),
    getBoundingClientRect:() => ({left:at - row.scrollLeft, right:at + w - row.scrollLeft, width:w}),
    closest:s => (s === '.tabs' ? row : s === 'button,a' ? t : null)}; return t; });
  row.querySelector = s => (s.includes('aria-selected=true') ? tabs[selected] || null : null);
  row.closest = s => (s === '.tabs' ? row : null);
  const document = {body:{}, addEventListener:(k, f) => { (listeners[k] = listeners[k] || []).push(f); },
    querySelector:() => null, querySelectorAll:s => (s === '.tabs' ? [row] : [])};
  const c = {window:{}, document, navigator:{}, setTimeout, clearTimeout, innerHeight:800, addEventListener() {},
    requestAnimationFrame:f => { f(); return 1; }, getComputedStyle:() => ({overflowX:overflow}),
    matchMedia:() => ({matches:true})};
  vm.createContext(c); vm.runInContext(KIT, c);
  const fire = (kind, target, extra = {}) => (listeners[kind] || []).forEach(f => f({target, ...extra}));
  return {row, tabs, UI:c.window.UI, fire};
}
const marks = r => ['more', 'moreStart', 'moreEnd'].filter(k => k in r.dataset).join(' ');

test('a cut row is marked at its end; scrolled to the end it is marked at its start instead', () => {
  const {row, UI, fire} = world([100, 100, 100, 100, 100]);
  UI.tabRows();
  assert.equal(marks(row), 'more moreEnd');
  row.scrollLeft = 100; fire('scroll', row);
  assert.equal(marks(row), 'more moreStart moreEnd', 'in the middle both edges hide tabs');
  row.scrollLeft = 200; fire('scroll', row);
  assert.equal(marks(row), 'more moreStart', 'at the end no chevron');
});

test('a row that fits, or one that wraps (wide screens), gets no marks', () => {
  const fits = world([100, 100]); fits.UI.tabRows();
  assert.equal(marks(fits.row), '');
  const wraps = world([100, 100, 100, 100], {overflow:'visible'}); wraps.UI.tabRows();
  assert.equal(marks(wraps.row), '');
});

test('the selected tab is brought into view when a row is first cut (About & updates opened at 320 px)', () => {
  const {row, tabs, UI} = world([100, 100, 100, 100, 100], {selected:4});
  UI.tabRows();
  const r = tabs[4].getBoundingClientRect();
  assert.ok(r.right <= 300, 'the selected last tab is inside the row: right ' + r.right);
});

test('a tap on the chevron scrolls the row on; a tap on a half-hidden tab brings it into view', () => {
  const {row, tabs, UI, fire} = world([100, 100, 100, 100, 100]);
  UI.tabRows();
  fire('click', row, {clientX:260});
  assert.equal(row.scrollLeft, 0, 'a tap on the fade beside the chevron does not scroll');
  fire('click', row, {clientX:290});
  assert.equal(row.scrollLeft, 200, 'scrolled on by most of the row width (210), capped at the end');
  row.scrollLeft = 0; fire('scroll', row);
  fire('click', row, {clientX:100});
  assert.equal(row.scrollLeft, 0, 'a tap between tabs, away from the chevron, does not scroll');
  fire('click', tabs[2]);
  assert.ok(tabs[2].getBoundingClientRect().right <= 300 - 56, 'the picked tab clears the chevron');
});

test('the kit draws the hint: a fade and a chevron pinned to the cut end, a fade at the cut start; no room taken', () => {
  assert.match(CSS, /\.tabs\[data-more-start\]\{[^}]*mask-image:linear-gradient\(90deg,transparent/);
  assert.match(CSS, /\.tabs\[data-more\]::before,\.tabs\[data-more\]::after\{content:'';position:sticky;right:0;[^}]*opacity:0;pointer-events:none/);
  assert.match(CSS, /\.tabs\[data-more\]::before\{order:98;width:56px;margin-left:-56px;background:linear-gradient\(90deg,transparent,var\(--bg\)/);
  assert.match(CSS, /\.tabs\[data-more\]::after\{order:99;z-index:1;width:24px;margin-left:-24px;background:var\(--text\);[^}]*mask:url/);
  assert.match(CSS, /\.tabs\[data-more-end\]::before,\.tabs\[data-more-end\]::after\{opacity:1\}/);
  assert.match(CSS, /\.tabs\[data-more-end\]::after\{pointer-events:auto/, 'only the chevron takes a tap; the fade lets taps reach the tab under it');
  assert.match(CSS, /\.tabs\[data-more\]\{scroll-padding-inline:40px 56px\}/, 'a tab reached by keyboard clears the fade');
  assert.doesNotMatch(CSS, /\.tabs\{background:linear-gradient/, 'the old faint shadow is gone');
});
