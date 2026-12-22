// Review card frame (ORCH-1467, report r-1122-0539-t_e02kil): the deck's keyboard ring touched the card and the counter
// line, the cards behind a short Stuck card peeked out under it, and Merge / Start helper hung loose below the card.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const css = fs.readFileSync(path.join(__dirname, '../../../workspace/src/orch_ui/static/widgets.css'), 'utf8');
// The rule that starts a line: ".review-main .swipe-desk{…}" (the phone rule, FX-06) is another rule.
const rule = sel => { const i = css.lastIndexOf('\n' + sel + '{'); assert.ok(i >= 0, 'no rule for ' + sel); return css.slice(i + 1, css.indexOf('}', i) + 1); };

test('the review deck has space inside its frame', () => {
  assert.match(rule('.swipe-desk'), /padding:var\(--s3\)/);
});

test('cards behind a short card are not drawn', () => {
  const r = css.split('\n').find(l => l.includes('>.swipe-card.under2{display:none}') && l.includes('.swipe-card.short'));
  assert.ok(r, 'under cards must be hidden while the top card is short');
});

test('a card\'s own answer buttons sit in a footer joined to the card', () => {
  const l = css.split('\n').find(l => l.includes('+ .swipe-actions:has(>.swipe-own:not([hidden]))'));
  assert.ok(l, 'footer rule');
  assert.match(l, /margin-top:calc\(-1 \* var\(--s4\)\)/);
  assert.match(l, /border:1px solid var\(--border\)/);
});

test('ORCH-4802: the pinned answer bar holds the buttons only; the lines stand in the card, a warning under its title', () => {
  const js = fs.readFileSync(path.join(__dirname, '../../../workspace/src/orch_ui/static/widgets.js'), 'utf8');
  assert.ok(!/acts\.append\([^)]*\bthenEl\b/.test(js), 'the lines are appended to the bar again');
  assert.match(js, /const placeThen=\(\)=>\{if\(!cur\)return;[\s\S]*?\.swipe-left\.open[\s\S]*?cur\.insertBefore\(thenEl,ft\)/);
  assert.ok(!css.includes('.swipe-actions .swipe-bar-then'), 'a rule still styles the lines in the bar');
});

test('ORCH-4802: a keyboard-focused answer row carries the focus ring, also when it is the picked one', () => {
  assert.match(rule('.opt-row:has(>.swipe-opt:focus-visible)'), /box-shadow:var\(--focus-ring\)/);
  assert.match(rule('.opt-row:has(>.swipe-opt[aria-pressed=true]):has(>.swipe-opt:focus-visible)'), /var\(--focus-ring\),inset/);
});

test('ORCH-4802: on a phone a focused control in a card scrolls up past the pinned answer bar', () => {
  assert.match(css, /@media\(max-width:720px\)\{\.swipe-card :is\(a,button,input,textarea,summary,\[tabindex\]\)\{scroll-margin-bottom:calc\(var\(--touch\) \* 5/);
});
