// ORCH-2709, ORCH-2686: a column that sticks and scrolls in itself (the ticket's Properties, Review's list beside the
// card) is sized from where it stands now. UI.fitColumns puts its top edge on the body as --col-top; a column that
// does not stick (a sheet on a phone, a column in the page flow) or is not shown leaves no value.
import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import {readFileSync} from 'node:fs';

const code = readFileSync(new URL('../static/components.js', import.meta.url), 'utf8');

function load(columns) {
  const props = new Map(); let writes = 0;
  const style = {getPropertyValue: k => props.get(k) || '', setProperty(k, v) { writes++; props.set(k, v); }, removeProperty(k) { writes++; props.delete(k); }};
  const body = {style, dataset: {}};
  const heard = {}, frames = [];
  const document = {body, addEventListener() {}, querySelector: () => null,
    querySelectorAll: sel => sel === '.rail-sheet,.review-side' ? columns : []};
  const window = {};
  vm.runInNewContext(code, {window, document, console, setTimeout, clearTimeout, innerHeight: 800,
    getComputedStyle: n => ({position: n.position}), addEventListener: (t, f) => { heard[t] = f; }, requestAnimationFrame: f => frames.push(f)});
  return {UI: window.UI, top: () => props.get('--col-top'), writes: () => writes, heard, frames};
}
const column = (top, position = 'sticky', shown = true) => ({position, getClientRects: () => shown ? [1] : [], getBoundingClientRect: () => ({top})});

test('the top edge of the column that sticks is on the body', () => {
  const col = column(348.6), page = load([col]);
  page.UI.fitColumns();
  assert.equal(page.top(), '349px');
});

test('a hidden column, a sheet and a column in the page flow leave no value', () => {
  for (const col of [column(300, 'sticky', false), column(0, 'fixed'), column(300, 'static')]) {
    const page = load([col]);
    page.UI.fitColumns();
    assert.equal(page.top(), undefined);
  }
  // the first one that sticks counts when another one is hidden
  const page = load([column(300, 'sticky', false), column(172)]);
  page.UI.fitColumns();
  assert.equal(page.top(), '172px');
});

test('the value goes away with the column, and the same value is not written twice', () => {
  const cols = [column(349)], page = load(cols);
  page.UI.fitColumns(); page.UI.fitColumns();
  assert.equal(page.writes(), 1);
  cols.length = 0;
  page.UI.fitColumns();
  assert.equal(page.top(), undefined);
});

test('a scroll or a resize measures once in the next frame, never in a loop', () => {
  const col = column(349), page = load([col]);
  assert.equal(typeof page.heard.scroll, 'function');
  assert.equal(typeof page.heard.resize, 'function');
  page.heard.scroll(); page.heard.scroll(); page.heard.resize();
  assert.equal(page.frames.length, 1);
  col.getBoundingClientRect = () => ({top: 92});
  page.frames.shift()();
  assert.equal(page.top(), '92px');
  assert.equal(page.frames.length, 0);
  page.heard.scroll();
  assert.equal(page.frames.length, 1);
});
