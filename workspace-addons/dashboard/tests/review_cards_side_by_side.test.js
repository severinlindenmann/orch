const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const read = p => fs.readFileSync(path.join(__dirname, p), 'utf8');
const ticket = read('../src/orch_dashboard/web/pages/ticket.js');
const css = read('../../../workspace/src/orch_ui/static/widgets.css'), kit = read('../../../workspace/src/orch_ui/static/review.js');

// ORCH-294: a Review card shows its pictures side by side, full width, readable, and long text folds.
test('card pictures fill the row side by side at a readable size', () => {
  assert.match(css, /\.decision-shown\{display:grid;grid-template-columns:repeat\(auto-fit,minmax\(min\(320px,100%\),1fr\)\)/);
  assert.match(css, /\.decision-shot \.opt-thumb\{height:clamp\(216px,24vw,360px\)/);
});
test('long card text folds behind Show more / Show less', () => {
  assert.match(kit, /UI\.moreText=/);
  assert.match(kit, /'Show more'/);
  assert.match(kit, /'Show less'/);
  assert.match(ticket, /window\.UI\.moreText\(clean\(card\.why\)\)/);
  assert.match(css, /\.more-text\.clamped>p\{display:-webkit-box;-webkit-line-clamp:3/);
});
test('tiles open large on click', () => {
  assert.match(kit, /UI\.reviewViewer\(out\.map/);
});

// ORCH-408: a check card shows its detail plainly lower down, never behind a Details toggle (owner rule).
test('the card document shows details as plain text, not a Details toggle', () => {
  const kitJs = read('../../../workspace/src/orch_ui/static/widgets.js');
  assert.match(kitJs, /el\('div','doc-details'\)/);
  assert.doesNotMatch(kitJs, /el\('details','doc-details'\)/);
  assert.doesNotMatch(kitJs, /el\('summary','','Details'\)/);
});

// ORCH-3491: option pictures on a Review card sit in one fixed frame each (the Decisions tab size), so the card does
// not jump while pictures load, a tall shot is not ten times its neighbour, and the Today picture shows.
test('option pictures on a review card keep one fixed frame', () => {
  assert.match(css, /\.swipe-card \.swipe-opts:not\(\.plain\) \.opt-thumb\{height:clamp\(216px,24vw,360px\)\}/);
  assert.match(css, /\.swipe-card \.swipe-opts:not\(\.plain\) \.opt-thumb>img\{position:absolute;inset:0;width:100%;height:100%;max-width:none;max-height:none;[^}]*object-fit:contain/);
  // phone: the frame takes the rest of the row, else a picture positioned absolute leaves it 0 px wide
  assert.match(css, /@container \(max-width:560px\)\{\n \.swipe-card \.swipe-opts:not\(\.plain\):not\(\.big\) \.opt-thumb\{flex:1 1 0;min-width:0\}/);
});

test('ORCH-4802: what each button does stays on its own line when the card has no what-is-left strip', () => {
  assert.ok(css.includes('.swipe-then:has(.swipe-left-then){display:grid;'));
});

test('ORCH-4802: only the helper\'s tasks make no box: one task is left out, more are a plain line', () => {
  const deck = read('../../../workspace/src/orch_ui/static/widgets.js');
  assert.match(deck, /if\(onlySteps\(it\)&&it\.preview\.steps\.length===1\)return false/);
  assert.match(deck, /rowOpts\(it\)\|\|onlySteps\(it\)\?' plain'/);
});
